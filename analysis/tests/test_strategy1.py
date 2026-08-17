import math
import unittest

from killtrenches_analysis.strategy1 import PricePoint, evaluate_path, normalize_quote_features


class StrategyOneTests(unittest.TestCase):
    def test_first_touch_win_after_delayed_entry(self) -> None:
        points = [
            PricePoint(0, 1.0),
            PricePoint(15_000, 1.1),
            PricePoint(16_000, 1.2),
            PricePoint(20_000, 1.5),
            PricePoint(25_000, 0.8),
        ]
        outcome = evaluate_path(points, 0, 15, 1, 60, 0.2, 0.2, 0.06)
        self.assertIsNotNone(outcome)
        assert outcome is not None
        self.assertEqual(outcome.entry_price, 1.2)
        self.assertEqual(outcome.result, "win")
        self.assertEqual(outcome.gross_return, 0.2)
        self.assertEqual(outcome.net_return, 0.14)

    def test_first_touch_loss_is_not_rescued_by_later_peak(self) -> None:
        points = [
            PricePoint(0, 1.0),
            PricePoint(16_000, 1.0),
            PricePoint(18_000, 0.7),
            PricePoint(20_000, 2.0),
        ]
        outcome = evaluate_path(points, 0, 15, 1, 60, 0.4, 0.2, 0.06)
        self.assertIsNotNone(outcome)
        assert outcome is not None
        self.assertEqual(outcome.result, "loss")
        self.assertEqual(outcome.gross_return, -0.2)

    def test_timeout_marks_to_last_observed_state(self) -> None:
        points = [PricePoint(0, 1.0), PricePoint(16_000, 1.0), PricePoint(30_000, 1.05)]
        outcome = evaluate_path(points, 0, 15, 1, 60, 0.4, 0.2, 0.06)
        self.assertIsNotNone(outcome)
        assert outcome is not None
        self.assertEqual(outcome.result, "timeout")
        self.assertAlmostEqual(outcome.gross_return, 0.05)
        self.assertAlmostEqual(outcome.net_return, -0.01)

    def test_quote_features_are_normalized_across_sol_and_usdc(self) -> None:
        sol = {
            "quote_is_usdc": 0.0,
            "quote_volume": 2.0,
            "buy_quote_volume": 2.0,
            "sell_quote_volume": 0.0,
            "net_quote_flow": 2.0,
            "volume_per_second": 1.0,
            "creator_quote_volume": 0.0,
            "log_initial_virtual_quote": math.log1p(30_000_000_000),
        }
        normalize_quote_features(sol, 80.0)
        self.assertEqual(sol["quote_volume"], 160.0)
        self.assertAlmostEqual(sol["log_initial_virtual_quote"], math.log1p(2400))


if __name__ == "__main__":
    unittest.main()
