import unittest

from compact_strategy4_historical_outcomes import (
    Episode,
    WSOL,
    finish_bars,
    outcome,
    price_quality,
    pearson,
    summarize_minute,
    update_bar,
)
from collections import Counter


class CompactOutcomeTests(unittest.TestCase):
    def test_thirty_minute_endpoint_is_outside_the_bar_range(self):
        start = 1_000
        self.assertEqual((start + 1_799 - start) // 60, 29)
        self.assertEqual((start + 1_800 - start) // 60, 30)
        self.assertFalse(start <= start + 1_800 < start + 1_800)

    def test_ohlc_and_missing_minutes_are_compacted_to_thirty_bars(self):
        bars = [None for _ in range(30)]
        bars[1] = update_bar(bars[1], 100, 2.0)
        bars[1] = update_bar(bars[1], 110, 3.0)
        bars[1] = update_bar(bars[1], 120, 1.0)
        finished, imputed = finish_bars(bars)

        self.assertEqual(len(finished), 30)
        self.assertEqual(finished[1]["open"], 2.0)
        self.assertEqual(finished[1]["high"], 3.0)
        self.assertEqual(finished[1]["low"], 1.0)
        self.assertEqual(finished[1]["close"], 1.0)
        self.assertEqual(finished[1]["swaps"], 3)
        self.assertEqual(finished[0]["close"], 2.0)
        self.assertTrue(finished[0]["imputed"])
        self.assertEqual(finished[2]["close"], 1.0)
        self.assertEqual(imputed, 29)

    def test_no_decodable_price_remains_explicit(self):
        finished, imputed = finish_bars([None for _ in range(30)])
        self.assertTrue(all(bar is None for bar in finished))
        self.assertEqual(imputed, 30)

    def test_no_outcome_swaps_carries_final_observation_price(self):
        finished, imputed = finish_bars([None for _ in range(30)], initial_price=2.5)
        self.assertEqual(imputed, 30)
        self.assertTrue(all(bar["close"] == 2.5 for bar in finished))
        self.assertTrue(all(bar["swaps"] == 0 for bar in finished))

    def test_minute_uses_median_execution_price(self):
        bar = summarize_minute([1.0, 1.1, 1000.0])
        self.assertEqual(bar["close"], 1.1)
        self.assertEqual(bar["swaps"], 3)

    def test_only_pumpswap_wsol_is_trusted(self):
        self.assertEqual(price_quality("pumpswap", WSOL)["status"], "trusted")
        self.assertEqual(price_quality("raydium-CLMM", WSOL)["status"], "quarantined")
        self.assertEqual(price_quality("pumpswap", None)["status"], "quarantined")

    def test_runner_doubles_market_cap_at_decision_time(self):
        episode = Episode(1, 1, "mint", "TEST", 0, 1800, 900_000.0, 1.0, 0.5, 20_000.0, 1.0)
        bars = [summarize_minute([1.0])] + [summarize_minute([2.3]) for _ in range(29)]
        row = outcome(episode, bars, Counter(), "pumpswap", WSOL)
        self.assertEqual(row["metrics"]["outcome_start_mcap_usd"], 450_000.0)
        self.assertTrue(row["metrics"]["serious_runner"])
        self.assertTrue(row["model_ready"])

    def test_pearson(self):
        self.assertAlmostEqual(pearson([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]), 1.0)


if __name__ == "__main__":
    unittest.main()
