#!/usr/bin/env python3

import math
import unittest

from model_contract import expanded_feature_names
from trajectory_features_v2 import (
    CoinContext,
    InitialBundleFeatures,
    SwapEvent,
    build_feature_vector,
)


def event(epoch: int, price: float, side: str = "buy", trader: str = "a") -> SwapEvent:
    return SwapEvent(epoch, epoch, 0, f"sig-{epoch}", side, 10.0, price, trader)


class TrajectoryFeaturesV2Tests(unittest.TestCase):
    def context(self) -> CoinContext:
        return CoinContext(
            migration_epoch=100,
            campaign_start_epoch=100,
            graduation_price_quote=1.0,
            campaign_start_price_quote=1.0,
            total_supply=1_000.0,
        )

    def history(self) -> list[SwapEvent]:
        return [
            event(100, 1.0), event(115, 1.1), event(130, 1.2),
            event(145, 1.15, "sell", "b"), event(160, 1.3),
            event(175, 1.4), event(190, 1.5), event(205, 1.6),
            event(220, 1.7), event(235, 1.8), event(250, 1.9),
            event(265, 2.0), event(280, 2.1), event(295, 2.2),
            event(310, 2.3), event(325, 2.4), event(340, 2.5),
            event(355, 2.6), event(370, 2.7), event(385, 2.8),
            event(400, 2.9), event(415, 3.0),
        ]

    def test_future_events_do_not_change_features_at_t(self) -> None:
        base = self.history()
        left = build_feature_vector(base, observation_epoch=400, context=self.context())
        right = build_feature_vector(
            [*base, event(405, 50.0, "sell", "future")],
            observation_epoch=400,
            context=self.context(),
        )
        self.assertEqual(left.keys(), right.keys())
        for name in left:
            if math.isnan(left[name]):
                self.assertTrue(math.isnan(right[name]), name)
            else:
                self.assertEqual(left[name], right[name], name)

    def test_flow_and_path_features_are_directionally_correct(self) -> None:
        values = build_feature_vector(
            self.history(), observation_epoch=400, context=self.context()
        )
        self.assertGreater(values["return_300s"], 1.0)
        self.assertGreater(values["buy_share_300s"], 0.5)
        self.assertGreater(values["directional_efficiency_300s"], 0.5)
        self.assertEqual(values["ha_1m_direction"], 1.0)

    def test_partial_and_completed_candles_are_distinct(self) -> None:
        values = build_feature_vector(
            self.history(), observation_epoch=400, context=self.context()
        )
        self.assertEqual(values["partial_1m_elapsed"], 40.0)
        self.assertFalse(math.isnan(values["raw_1m_return"]))

    def test_bundle_missingness_is_explicit(self) -> None:
        values = build_feature_vector(
            self.history(), observation_epoch=400, context=self.context()
        )
        self.assertEqual(values["bundle_state_available"], 0.0)
        self.assertTrue(math.isnan(values["bundle_known_owner_retention_pct"]))

    def test_market_cap_requires_only_causal_context(self) -> None:
        values = build_feature_vector(
            self.history(), observation_epoch=400, context=self.context()
        )
        self.assertAlmostEqual(math.exp(values["log_market_cap_usd"]), 2_900.0)

    def test_reference_row_exactly_matches_declared_contract(self) -> None:
        values = build_feature_vector(
            self.history(), observation_epoch=400, context=self.context()
        )
        self.assertEqual(set(values), set(expanded_feature_names()))

    def test_initial_bundle_fields_are_static_and_validated(self) -> None:
        values = build_feature_vector(
            self.history(),
            observation_epoch=400,
            context=self.context(),
            initial_bundle=InitialBundleFeatures(40.0, 30.0, 4, 0.8),
        )
        self.assertEqual(values["initial_bundled_supply_pct"], 40.0)
        self.assertEqual(values["initial_largest_cluster_pct"], 30.0)
        self.assertEqual(values["initial_cluster_wallet_count"], 4.0)
        self.assertEqual(values["bundle_fingerprint_confidence"], 0.8)


if __name__ == "__main__":
    unittest.main()
