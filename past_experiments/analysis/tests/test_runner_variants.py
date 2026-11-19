import unittest

from killtrenches_analysis.harvest_matrix import EnrichedCandidate
from killtrenches_analysis.paper import Candidate, PaperConfig, PricePoint
from killtrenches_analysis.runner_variants import Variant, evaluate_variant


def row(creator_sells=()):
    return EnrichedCandidate(
        base=Candidate("mint", 0, 0, "creator", "sig", False, 0, 0, 0, 0, 1, 1),
        recent_buy_count=1,
        recent_sell_count=0,
        visible_creator_sell_sol=0,
        visible_creator_sells=creator_sells,
        creator_prior_10k_hits=1,
        creator_prior_15k_hits=1,
    )


class VariantTests(unittest.TestCase):
    def test_partial_at_double_keeps_half_running(self):
        config = PaperConfig(
            decision_seconds=1,
            entry_latency_seconds=0,
            exit_latency_seconds=0,
            horizon_seconds=10,
            stop_loss=0.08,
        )
        points = [
            PricePoint(1_000, 1.0),
            PricePoint(2_000, 2.0),
            PricePoint(3_000, 3.0),
        ]
        variant = Variant("partial", 0.30, 2.0, 1.0, 0.5)
        result = evaluate_variant(row(), points, config, variant)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertAlmostEqual(result.gross_return, 1.5)
        self.assertTrue(result.partial_taken)

    def test_creator_sell_is_only_actioned_after_observation(self):
        config = PaperConfig(
            decision_seconds=1,
            entry_latency_seconds=0,
            exit_latency_seconds=1,
            horizon_seconds=10,
            stop_loss=0.08,
        )
        points = [
            PricePoint(1_000, 1.0),
            PricePoint(2_000, 1.2),
            PricePoint(3_000, 0.5),
        ]
        variant = Variant("creator", 0.30, 2.0, exit_on_creator_sell=True)
        result = evaluate_variant(row(((2_000, 1.0),)), points, config, variant)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.exit_reason, "creator_sell")
        self.assertAlmostEqual(result.gross_return, -0.5)


if __name__ == "__main__":
    unittest.main()
