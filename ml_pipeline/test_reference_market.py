#!/usr/bin/env python3

import unittest

from fetch_sol_usd_candles import complete_candles
from reference_market import CausalReferenceSeries, CompletedCandle


class ReferenceMarketTests(unittest.TestCase):
    def series(self) -> CausalReferenceSeries:
        return CausalReferenceSeries([
            CompletedCandle(60, 60, 100.0),
            CompletedCandle(120, 60, 110.0),
            CompletedCandle(180, 60, 121.0),
        ])

    def test_close_is_not_visible_before_candle_completes(self) -> None:
        series = self.series()
        with self.assertRaises(ValueError):
            series.at_or_before(119)
        self.assertEqual(series.at_or_before(120), 100.0)
        self.assertEqual(series.at_or_before(179), 100.0)
        self.assertEqual(series.at_or_before(180), 110.0)

    def test_return_uses_only_completed_closes(self) -> None:
        series = self.series()
        self.assertAlmostEqual(series.return_over(240, 60), 0.1)

    def test_gaps_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "gap"):
            CausalReferenceSeries([
                CompletedCandle(60, 60, 100.0),
                CompletedCandle(180, 60, 110.0),
            ])

    def test_short_provider_gap_is_causally_forward_filled(self) -> None:
        rows = complete_candles({60: 100.0, 180: 102.0}, 60, 240)
        self.assertEqual([row["close_usd"] for row in rows], [100.0, 100.0, 102.0])
        self.assertEqual(
            [row["forward_filled"] for row in rows], [False, True, False]
        )

    def test_leading_provider_gap_remains_fatal(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "beyond causal fill policy"):
            complete_candles({120: 100.0}, 60, 180)


if __name__ == "__main__":
    unittest.main()
