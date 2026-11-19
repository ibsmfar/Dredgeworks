import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from rl_trader.collector_db import CampaignRow, materialize_campaign, _epoch_ms
from rl_trader.config import EnvironmentConfig, FeatureConfig
from rl_trader.contracts import BundleEstimate
from rl_trader.live_service import CampaignRuntime


class LiveParityTests(unittest.TestCase):
    def test_nanosecond_timestamps_stay_in_the_original_millisecond(self):
        base = _epoch_ms("2026-09-04T20:57:04+00:00")
        self.assertEqual(_epoch_ms("2026-09-04T20:57:04.656164284+00:00"), base + 656)
        self.assertEqual(_epoch_ms("2026-09-04T20:57:04.999999999Z"), base + 999)
        self.assertEqual(_epoch_ms("2026-09-04T16:57:04.656164284-04:00"), base + 656)

    def test_live_frames_match_materialization_through_partial_second_and_drain(self):
        base = 1_800_000_000_000
        activated, retired = base + 100, base + 35_000
        bundle = BundleEstimate(10, 4, 1, 5, activated, "test")
        campaign = CampaignRow(
            "parity", 1, "mint", "pool", "test", activated, retired,
            1_000_000, .15, 150_000, 50_000, 15_000, 8_000, 15 / 23,
            bundle, "retired", "test_complete", "pool-state-v3-causal-stream",
        )

        def stamp(milliseconds):
            return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat()

        swaps = [{
            "observed_at": stamp(base + 10_100), "signature": "swap", "slot": 2,
            "mint": "mint", "pool": "pool", "side": "buy", "token_amount": 1,
            "quote_sol": .002, "quote_usd": .3, "price_usd": .3,
            "trader": "trader", "token_reserve": 100_000, "quote_reserve_sol": 200,
        }]
        states = [
            {"observed_at": stamp(base + 500), "price_usd": .2,
             "token_reserve": 100_000, "liquidity_usd": 40_000},
            {"observed_at": stamp(base + 10_500), "price_usd": 0,
             "token_reserve": 0, "liquidity_usd": 0},
        ]

        class Database:
            def campaign(self, _): return campaign
            def bundle_snapshots(self, _): return [(activated, bundle)]
            def raw_swaps(self, _): return swaps
            def raw_pool_states(self, _): return states
            def latest_heartbeat(self, _): return retired // 1000
            def raw_swap_rows(self, _, start, end):
                return [r for r in swaps if start <= _epoch_ms(r["observed_at"]) < end]
            def raw_pool_state_rows(self, _, start, end):
                return [r for r in states if start <= _epoch_ms(r["observed_at"]) < end]

        database = Database()
        expected = materialize_campaign(database, campaign.campaign_id)
        with patch("rl_trader.live_service.LivePaperSession", return_value=SimpleNamespace(ingest=lambda _: None)):
            runtime = CampaignRuntime(campaign, database, None, None, None, Path("unused"),
                                      "test", 0, EnvironmentConfig(), FeatureConfig())
            # Multiple incremental advances must equal one historical pass.
            runtime.advance(base + 9_000)
            runtime.advance(retired)
            np.testing.assert_array_equal(np.stack([f.features for f in runtime.frames]), expected.features)
            np.testing.assert_array_equal([f.mark_price_usd for f in runtime.frames], expected.mark_prices_usd)
            self.assertEqual(runtime.frames[0].mark_price_usd, .2)
            self.assertEqual(runtime.frames[9].mark_price_usd, 0)
            self.assertFalse(runtime.frames[9].executable_sell)
            with self.assertRaisesRegex(ValueError, "legacy collector admission paused"):
                CampaignRuntime(replace(campaign, market_state_version="pool-state-v2"), database,
                                None, None, None, Path("unused"), "test", 0,
                                EnvironmentConfig(), FeatureConfig())


if __name__ == "__main__":
    unittest.main()
