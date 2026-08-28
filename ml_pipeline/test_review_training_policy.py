from __future__ import annotations

import unittest

from review_training_policy import (
    ALL_DATES,
    EXPERIMENTAL_INCLUDED,
    SELECTED_TARGETS,
    UNTOUCHED_HOLDOUT_DATES,
    approved_features,
    excluded_features,
)


class ReviewTrainingPolicyTest(unittest.TestCase):
    def test_feature_exclusions_and_time_candidates(self) -> None:
        declared = (
            "log_market_cap_usd", "log_liquidity", "hour_sin", "hour_cos",
            "sol_return_300s", "initial_bundled_supply_pct",
            "initial_largest_cluster_pct", "net_flow_over_liquidity_15s",
        )
        selected = approved_features(declared)
        self.assertEqual(
            selected,
            ("log_market_cap_usd", "hour_sin", "hour_cos", "initial_bundled_supply_pct"),
        )
        self.assertEqual(set(EXPERIMENTAL_INCLUDED), {"hour_sin", "hour_cos"})
        self.assertEqual(len(excluded_features(declared)), 4)

    def test_date_and_target_contract(self) -> None:
        self.assertEqual(len(ALL_DATES), 20)
        self.assertEqual(UNTOUCHED_HOLDOUT_DATES, tuple(f"2026-08-{d:02d}" for d in range(19, 24)))
        self.assertEqual(len(SELECTED_TARGETS), 12)


if __name__ == "__main__":
    unittest.main()
