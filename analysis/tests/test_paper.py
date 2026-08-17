import unittest

from killtrenches_analysis.paper import (
    Candidate,
    PaperConfig,
    PricePoint,
    candidate_passes,
    evaluate_candidate,
)


def candidate(**overrides: object) -> Candidate:
    values: dict[str, object] = {
        "mint": "mint",
        "launch_ms": 0,
        "wallet_buy_ms": 1_000,
        "creator": "creator",
        "launch_signature": "signature",
        "mayhem": False,
        "create_buy_sol": 3.0,
        "creator_prior_launches": 0,
        "first_second_volume_sol": 4.0,
        "first_second_wallets": 3,
        "target_remaining_fraction": 0.5,
        "activity_count": 1,
    }
    values.update(overrides)
    return Candidate(**values)  # type: ignore[arg-type]


class PaperTests(unittest.TestCase):
    def test_wallet_signal_cannot_be_used_before_wallet_buy(self) -> None:
        config = PaperConfig(
            decision_seconds=5,
            entry_latency_seconds=1,
            exit_latency_seconds=1,
            horizon_seconds=30,
            round_trip_cost_bps=0,
        )
        trade = evaluate_candidate(
            candidate(wallet_buy_ms=8_000),
            [
                PricePoint(0, 1.0),
                PricePoint(9_000, 1.0),
                PricePoint(10_000, 1.5),
            ],
            config,
            1.0,
        )
        self.assertIsNotNone(trade)
        assert trade is not None
        self.assertEqual(trade.signal_ms, 8_000)
        self.assertEqual(trade.entry_ms, 9_000)

    def test_exit_latency_preserves_gap_through_stop(self) -> None:
        config = PaperConfig(
            decision_seconds=5,
            entry_latency_seconds=1,
            exit_latency_seconds=1,
            horizon_seconds=30,
            stop_loss=0.20,
            round_trip_cost_bps=0,
        )
        trade = evaluate_candidate(
            candidate(),
            [
                PricePoint(0, 1.0),
                PricePoint(6_000, 1.0),
                PricePoint(7_000, 0.75),
                PricePoint(8_000, 0.50),
            ],
            config,
            1.0,
        )
        self.assertIsNotNone(trade)
        assert trade is not None
        self.assertEqual(trade.exit_reason, "stop_loss")
        self.assertAlmostEqual(trade.gross_return, -0.50)

    def test_filters_are_explicit(self) -> None:
        config = PaperConfig(
            min_create_buy_sol=2.0,
            max_creator_prior_launches=1,
            min_first_second_volume_sol=3.0,
            min_first_second_wallets=2,
            min_target_remaining_fraction=0.25,
        )
        self.assertEqual(candidate_passes(candidate(), config), (True, "accepted"))
        self.assertEqual(
            candidate_passes(candidate(activity_count=0), config),
            (False, "inactive_at_decision"),
        )
        self.assertEqual(
            candidate_passes(candidate(mayhem=True), config), (False, "mayhem")
        )


if __name__ == "__main__":
    unittest.main()
