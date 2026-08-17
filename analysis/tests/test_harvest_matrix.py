import unittest

from killtrenches_analysis.harvest_matrix import evaluate_runner
from killtrenches_analysis.paper import Candidate, PaperConfig, PricePoint


def candidate() -> Candidate:
    return Candidate(
        mint="mint",
        launch_ms=0,
        wallet_buy_ms=0,
        creator="creator",
        launch_signature="signature",
        mayhem=False,
        create_buy_sol=0.0,
        creator_prior_launches=0,
        first_second_volume_sol=0.0,
        first_second_wallets=0,
        target_remaining_fraction=1.0,
        activity_count=1,
    )


class RunnerTests(unittest.TestCase):
    def test_runner_keeps_upside_beyond_fixed_take_profit(self) -> None:
        config = PaperConfig(
            decision_seconds=1,
            entry_latency_seconds=0,
            exit_latency_seconds=0,
            horizon_seconds=10,
            stop_loss=0.20,
        )
        points = [
            PricePoint(1_000, 1.00),
            PricePoint(2_000, 1.20),
            PricePoint(3_000, 1.50),
            PricePoint(4_000, 1.40),
        ]
        result = evaluate_runner(candidate(), points, config, 0.10, 0.05)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.exit_reason, "trailing_stop")
        self.assertAlmostEqual(result.gross_return, 0.40)
        self.assertEqual(result.entry_ms, 1_000)
        self.assertEqual(result.exit_ms, 4_000)

    def test_runner_preserves_gap_through_after_exit_latency(self) -> None:
        config = PaperConfig(
            decision_seconds=1,
            entry_latency_seconds=0,
            exit_latency_seconds=1,
            horizon_seconds=10,
            stop_loss=0.10,
        )
        points = [
            PricePoint(1_000, 1.00),
            PricePoint(2_000, 0.89),
            PricePoint(3_000, 0.40),
        ]
        result = evaluate_runner(candidate(), points, config, 0.10, 0.05)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.exit_reason, "hard_stop")
        self.assertAlmostEqual(result.gross_return, -0.60)


if __name__ == "__main__":
    unittest.main()
