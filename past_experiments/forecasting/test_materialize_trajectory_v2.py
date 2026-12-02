#!/usr/bin/env python3

import math
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from model_contract import expanded_feature_names
from materialize_trajectory_v2 import (
    IndexedInterval,
    MintSchedule,
    ScheduledRow,
    build_indexed_features,
    build_targets,
    process_mint_events,
    target_names,
)
from trajectory_features_v2 import CoinContext, SwapEvent, build_feature_vector


def event(epoch: int, price: float, side: str = "buy", trader: str = "a") -> SwapEvent:
    return SwapEvent(epoch, epoch, 0, f"sig-{epoch}-{side}", side, 10.0, price, trader)


class MaterializeTrajectoryV2Tests(unittest.TestCase):
    def history(self) -> list[SwapEvent]:
        values = []
        for epoch in range(100, 1001, 5):
            price = 1.0 + (epoch - 100) / 1000.0
            values.append(event(epoch, price, "buy" if epoch % 15 else "sell", str(epoch % 7)))
        return values

    def test_indexed_features_match_reference_for_available_formulas(self) -> None:
        events = self.history()
        indexed = IndexedInterval(events, 100, 1001)
        actual = build_indexed_features(
            indexed, 700, migration_epoch=100, campaign_ordinal=0,
            prior_campaign_end=None, graduation_price=1.0,
            known_lifetime_high=max(item.price_quote for item in events if item.epoch <= 700),
            initial_bundle={
                "initial_bundled_supply_pct": math.nan,
                "initial_largest_cluster_pct": math.nan,
                "initial_cluster_wallet_count": math.nan,
                "bundle_fingerprint_confidence": math.nan,
            },
            bundle_snapshot={
                "bundle_state_available": 0.0,
                "bundle_known_owner_remaining_supply_pct": math.nan,
                "bundle_known_owner_retention_pct": math.nan,
                "bundle_unattributed_outflow_supply_pct": math.nan,
                "bundle_tracked_owner_count": math.nan,
                "bundle_tracked_account_count": math.nan,
                "bundle_seconds_since_last_event": math.nan,
            },
            total_supply=1_000.0,
        )
        expected = build_feature_vector(
            events, observation_epoch=700,
            context=CoinContext(
                migration_epoch=100, campaign_start_epoch=100,
                graduation_price_quote=1.0, campaign_start_price_quote=1.0,
                total_supply=1_000.0,
            ),
        )
        self.assertEqual(set(actual), set(expanded_feature_names()))
        excluded = {
            "drawdown_from_known_lifetime_high",
            *[name for name in actual if name.startswith("graduate_")],
            *[name for name in actual if name.startswith("active_graduate_")],
            *[name for name in actual if name.startswith("top5_activity_")],
            *[name for name in actual if name.startswith("cross_section_")],
            *[name for name in actual if name.startswith("sol_") or name.startswith("btc_")],
            "graduation_count_300s", "graduation_count_3600s",
        }
        for name in actual:
            if name in excluded:
                continue
            left, right = actual[name], expected[name]
            if math.isnan(left) or math.isnan(right):
                self.assertTrue(math.isnan(left) and math.isnan(right), name)
            else:
                self.assertAlmostEqual(left, right, places=10, msg=name)

    def test_targets_have_declared_shape_and_use_future(self) -> None:
        events = self.history()
        indexed = IndexedInterval(events, 100, 1001)
        values = build_targets(indexed, 500, indexed.price_at(500))
        self.assertEqual(set(values), set(target_names()))
        self.assertGreater(values["terminal_return_300s"], 0)
        self.assertGreaterEqual(values["mfe_300s"], values["terminal_return_300s"])

    def test_direct_event_materialization_needs_no_transaction_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            context = root / "context.sqlite"
            sqlite3.connect(context).close()
            reference = root / "reference.json"
            reference.write_text(json.dumps({
                "granularity_seconds": 60,
                "candles": [
                    {"start_epoch": epoch, "close_usd": 100.0}
                    for epoch in range(-4000, 1400, 60)
                ],
            }))
            schedule = MintSchedule(
                "mint", "pool", 100,
                (ScheduledRow(500, 100, 1001),),
            )
            matrix, labels, epochs, starts, ordinals = process_mint_events(
                str(context), schedule, str(reference), self.history()
            )
            self.assertEqual(matrix.shape, (1, len(expanded_feature_names())))
            self.assertEqual(labels.shape, (1, len(target_names())))
            self.assertEqual(epochs.tolist(), [500])
            self.assertEqual(starts.tolist(), [100])
            self.assertEqual(ordinals.tolist(), [0])


if __name__ == "__main__":
    unittest.main()
