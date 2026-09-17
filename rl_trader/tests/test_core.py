from __future__ import annotations

import tempfile
import random
import unittest
import json
from types import SimpleNamespace
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from rl_trader.config import AgentConfig, EnvironmentConfig, FeatureConfig
from rl_trader.collector_db import CampaignRow, materialize_campaign
from rl_trader.cli import chronological_mint_disjoint_split, verified_partition, command_evaluate
from rl_trader.counterfactual import (
    build_forward_evaluation,
    generate_counterfactuals,
)
from rl_trader.contracts import BundleEstimate, FunnelSnapshot, MarketFrame, SwapEvent
from rl_trader.environment import POSITION_FEATURE_NAMES, ReplayEnvironment
from rl_trader.features import CausalFeatureBuilder
from rl_trader.replay import ExperienceEpisode, PersistentReplayBuffer
from rl_trader.synthetic import synthetic_trajectory
from rl_trader.trajectory import TrajectoryStore


class FeatureTests(unittest.TestCase):
    def test_swap_then_drain_in_same_second_keeps_zero_mark(self):
        activation = FunnelSnapshot(1_800_000_000_000, "test", 150_000, 50_000,
                                    15_000, 8_000, 15 / 23)
        bundle = BundleEstimate(10, 4, 1, 5, activation.activated_at_ms, "test")
        builder = CausalFeatureBuilder(activation, bundle)
        event = SwapEvent(activation.activated_at_ms + 100, "sig", 1, "mint", "pool",
                          "buy", 100, 1_000, 1.0, "wallet")
        frame = builder.push_second(activation.activated_at_ms, [event],
                                    market_cap_usd=0, liquidity_usd=0, mark_price_usd=0,
                                    buy_price_usd=0, sell_price_usd=0, token_reserve=0,
                                    quote_reserve_usd=0, executable_buy=False,
                                    executable_sell=False)
        self.assertEqual(frame.mark_price_usd, 0)
        self.assertTrue(np.all(np.isfinite(frame.features)))
        self.assertGreater(frame.features[builder.names.index("w5_log_buy_usd")], 0)

    def test_feature_builder_is_causal_and_contiguous(self):
        activation = FunnelSnapshot(1_800_000_000_000, "test", 150_000, 50_000,
                                    15_000, 8_000, 15 / 23)
        bundle = BundleEstimate(10, 4, 1, 5, activation.activated_at_ms, "test-v1")
        builder = CausalFeatureBuilder(activation, bundle, FeatureConfig())
        event = SwapEvent(activation.activated_at_ms + 100, "sig", 1, "mint", "pool",
                          "buy", 100, 1_000, 1.0, "wallet")
        first = builder.push_second(activation.activated_at_ms, [event], market_cap_usd=150_000,
                                    liquidity_usd=50_000, mark_price_usd=1,
                                    buy_price_usd=1.01, sell_price_usd=.99,
                                    token_reserve=50_000, quote_reserve_usd=50_000,
                                    executable_buy=True, executable_sell=True)
        second = builder.push_second(activation.activated_at_ms + 1_000, [],
                                     market_cap_usd=150_000, liquidity_usd=50_000,
                                     mark_price_usd=1, buy_price_usd=1.01,
                                     sell_price_usd=.99, executable_buy=True,
                                     token_reserve=50_000, quote_reserve_usd=50_000,
                                     executable_sell=True)
        self.assertEqual(len(first.features), len(builder.names))
        self.assertTrue(np.all(np.isfinite(second.features)))
        with self.assertRaises(ValueError):
            builder.push_second(activation.activated_at_ms + 3_000, [],
                                market_cap_usd=150_000, liquidity_usd=50_000,
                                mark_price_usd=1, buy_price_usd=1, sell_price_usd=1,
                                token_reserve=50_000, quote_reserve_usd=50_000,
                                executable_buy=True, executable_sell=True)


class StorageTests(unittest.TestCase):
    def test_admission_hold_blocks_both_policy_training_paths(self):
        from rl_trader.v2.training import _load_partition
        with tempfile.TemporaryDirectory() as directory:
            store = TrajectoryStore(Path(directory))
            (store.root / "TRAINING_BLOCKED.json").write_text('{"reason":"pending repair"}')
            with self.assertRaisesRegex(ValueError, "corpus admission blocked"):
                verified_partition(store, {}, "train")
            with self.assertRaisesRegex(ValueError, "corpus admission blocked"):
                _load_partition(store, {}, "train")
            store.close()

    def test_frozen_partition_rejects_replaced_data(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TrajectoryStore(Path(directory))
            original = synthetic_trajectory("frozen", seconds=60)
            store.put(original)
            digest = store.connection.execute("SELECT sha256 FROM trajectories").fetchone()[0]
            manifest = {"version": "rl_chronological_mint_time_disjoint_split_v3",
                        "feature_schema_version": FeatureConfig().schema_version,
                        "train": ["frozen"], "trajectory_sha256": {"frozen": digest}}
            self.assertEqual(len(verified_partition(store, manifest, "train")), 1)
            # Identical rebuild is allowed without replacing the shard.
            path = store.put(original)
            modified = path.stat().st_mtime_ns
            self.assertEqual(store.put(original).stat().st_mtime_ns, modified)
            original.features[0, 0] += 1
            with self.assertRaisesRegex(ValueError, "immutable trajectory differs"):
                store.put(original)
            self.assertEqual(len(verified_partition(store, manifest, "train")), 1)
            # The frozen partition also rejects out-of-band index corruption.
            store.connection.execute("UPDATE trajectories SET sha256=?", ("0" * 64,))
            store.connection.commit()
            with self.assertRaisesRegex(ValueError, "frozen trajectory changed"):
                verified_partition(store, manifest, "train")
            store.close()

    def test_final_test_requires_explicit_frozen_authorization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "split.json"
            manifest.write_text(json.dumps({}))
            with self.assertRaisesRegex(ValueError, "separately frozen policy"):
                command_evaluate(SimpleNamespace(trajectory_store=str(root / "market"),
                                 split_manifest=str(manifest), partition="test", test_authorization=None))

    def test_chronological_split_purges_training_outcomes_crossing_next_period(self):
        trajectories = [synthetic_trajectory(str(index), seconds=120,
                        start_ms=1_800_000_000_000 + index * 100_000) for index in range(8)]
        manifest = chronological_mint_disjoint_split(trajectories, .5, .25)
        self.assertNotIn("3", manifest["train"])
        self.assertNotIn("5", manifest["development"])
        self.assertIn("3", manifest["purged_cross_boundary_time_campaigns"])
        self.assertIn("5", manifest["purged_cross_boundary_time_campaigns"])

    def test_chronological_split_purges_mints_that_cross_boundaries(self):
        trajectories = [
            synthetic_trajectory(str(index), start_ms=1_800_000_000_000 + index * 1_000_000)
            for index in range(7)
        ]
        trajectories[3].mint = trajectories[1].mint
        manifest = chronological_mint_disjoint_split(trajectories, 0.5, 0.25)
        all_ids = set(manifest["train"] + manifest["development"] + manifest["test"])
        self.assertNotIn(trajectories[1].campaign_id, all_ids)
        self.assertNotIn(trajectories[3].campaign_id, all_ids)
        self.assertIn(trajectories[1].mint, manifest["purged_cross_boundary_mints"])

    def test_trajectory_round_trip_and_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TrajectoryStore(Path(directory))
            original = synthetic_trajectory("round-trip", seconds=120)
            store.put(original)
            loaded = store.get("round-trip")
            np.testing.assert_array_equal(original.features, loaded.features)
            self.assertEqual(original.feature_names, loaded.feature_names)

    def test_training_replay_rejects_partial_episode(self):
        with tempfile.TemporaryDirectory() as directory:
            replay = PersistentReplayBuffer(Path(directory))
            episode = ExperienceEpisode(
                "partial", "campaign", "policy", np.zeros((2, 30, 3), np.float32),
                np.zeros((2, 7), np.float32), np.zeros(2, np.int64),
                np.zeros(2, np.float32), np.zeros(2, np.bool_), complete=False,
            )
            with self.assertRaisesRegex(ValueError, "only terminal, validated"):
                replay.add(episode)
            self.assertEqual(len(replay), 0)

    def test_campaign_balanced_sampling_ignores_variant_count(self):
        with tempfile.TemporaryDirectory() as directory:
            replay = PersistentReplayBuffer(Path(directory))

            def episode(identifier, campaign):
                return ExperienceEpisode(
                    identifier, campaign, "test",
                    np.zeros((2, 30, 3), np.float32),
                    np.zeros((2, 7), np.float32),
                    np.zeros(2, np.int64), np.zeros(2, np.float32),
                    np.asarray([False, True]), variant_kind="test",
                )

            replay.add_many([
                episode(f"many-{index}", "many") for index in range(10)
            ] + [episode("single-0", "single")])
            sampled = replay.sample(4_000, alpha=0.0, beta=0.0, rng=random.Random(9))
            many = sum(item.campaign_id == "many" for item, _ in sampled)
            self.assertGreater(many, 1_800)
            self.assertLess(many, 2_200)

    def test_replay_persists_one_market_copy_per_campaign(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            replay = PersistentReplayBuffer(root)
            frames = np.arange(180, dtype=np.float32).reshape(2, 30, 3)

            def episode(identifier):
                return ExperienceEpisode(
                    identifier, "shared", "test", frames.copy(),
                    np.zeros((2, 7), np.float32), np.zeros(2, np.int64),
                    np.zeros(2, np.float32), np.asarray([False, True]),
                    variant_kind="test",
                )

            replay.add_many([episode("first"), episode("second")])
            self.assertEqual(len(list((root / "market_blocks").glob("*.npz"))), 1)
            self.assertEqual(len(list((root / "experience").glob("*.npz"))), 2)
            with np.load(next((root / "experience").glob("*.npz"))) as stored:
                self.assertNotIn("frame_blocks", stored.files)
            np.testing.assert_array_equal(replay.get("second").frame_blocks, frames)
            replay.delete("first")
            self.assertEqual(len(list((root / "market_blocks").glob("*.npz"))), 1)
            replay.delete("second")
            self.assertEqual(len(list((root / "market_blocks").glob("*.npz"))), 0)

    def test_atomic_package_rejects_all_when_one_episode_is_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            replay = PersistentReplayBuffer(Path(directory))
            valid = ExperienceEpisode(
                "valid", "campaign", "test",
                np.zeros((2, 30, 3), np.float32), np.zeros((2, 7), np.float32),
                np.zeros(2, np.int64), np.zeros(2, np.float32),
                np.asarray([False, True]), variant_kind="test",
            )
            invalid = ExperienceEpisode(
                "invalid", "campaign", "test",
                np.zeros((2, 30, 3), np.float32), np.zeros((2, 7), np.float32),
                np.zeros(2, np.int64), np.zeros(2, np.float32),
                np.asarray([False, False]), variant_kind="test",
            )
            with self.assertRaises(ValueError):
                replay.add_many([valid, invalid])
            self.assertEqual(len(replay), 0)

    def test_materialization_uses_latest_heartbeat_as_watermark(self):
        activated = 1_800_000_000_000
        retired = activated + 35_000
        bundle = BundleEstimate(10, 4, 1, 5, activated, "test-v1")
        campaign = CampaignRow(
            "watermark", 7, "mint", "pool", "test", activated, retired,
            1_000_000, 0.15, 150_000, 50_000, 15_000, 8_000,
            15 / 23, bundle, "retired", "test_complete", "pool-state-v3-causal-stream",
        )

        class Database:
            def campaign(self, campaign_id):
                self.assert_campaign_id = campaign_id
                return campaign

            def bundle_snapshots(self, campaign_id):
                return [(activated, bundle)]

            def raw_swaps(self, campaign_id):
                return []

            def raw_pool_states(self, campaign_id):
                return []

            def latest_heartbeat(self, run_id):
                return retired // 1_000

        trajectory = materialize_campaign(Database(), campaign.campaign_id)
        self.assertTrue(np.all(trajectory.collector_healthy))
        self.assertEqual(len(trajectory.timestamps_ms), 36)

        class DelayedBundleDatabase(Database):
            def bundle_snapshots(self, campaign_id):
                return [(activated + 10_000, bundle)]

        with self.assertRaisesRegex(ValueError, "unavailable at activation"):
            materialize_campaign(DelayedBundleDatabase(), campaign.campaign_id)

        campaign = replace(campaign, market_state_version="pool-state-v2")
        with self.assertRaisesRegex(ValueError, "live admission paused"):
            materialize_campaign(Database(), campaign.campaign_id)
        campaign = replace(campaign, market_state_version="pool-state-v3-causal-stream")

        # If activation happens midway through a second, a subsequent drain
        # in that partial second still governs the first full-second frame.
        campaign = replace(campaign, activated_at_ms=activated + 100)

        class DrainedDatabase(Database):
            def raw_pool_states(self, campaign_id):
                return [{"observed_at": datetime.fromtimestamp((activated + 500) / 1000, timezone.utc).isoformat(),
                         "price_usd": 0.0, "token_reserve": 0.0, "liquidity_usd": 0.0}]

        trajectory = materialize_campaign(DrainedDatabase(), campaign.campaign_id)
        self.assertEqual(int(trajectory.timestamps_ms[0]), activated + 1000)
        self.assertTrue(np.all(trajectory.mark_prices_usd == 0))
        self.assertFalse(trajectory.executable_buy.any())


class EnvironmentTests(unittest.TestCase):
    def test_evaluation_records_drawdown_between_action_times(self):
        trajectory = synthetic_trajectory("intrastep", seconds=90)
        trajectory.mark_prices_usd[:] = 1
        trajectory.token_reserves[:] = 1_000_000
        trajectory.quote_reserves_usd[:] = 1_000_000
        trajectory.mark_prices_usd[45] = .1
        trajectory.quote_reserves_usd[45] = 100_000
        environment = ReplayEnvironment(trajectory, track_equity_path=True)
        result = environment.step(4)
        self.assertLess(min(result.info["equity_path"]), 60)
        self.assertGreater(result.info["equity_after"], 490)

    def test_hold_runner_and_rug_have_correct_reward_sign(self):
        for pattern, sign in (("runner", 1), ("rug", -1)):
            environment = ReplayEnvironment(synthetic_trajectory(pattern, seconds=180, pattern=pattern),
                                            EnvironmentConfig())
            observation = environment.reset()
            total = 0.0
            while observation is not None:
                result = environment.step(4)
                total += result.reward
                observation = result.observation
            self.assertGreater(total * sign, 0)

    def test_flat_has_zero_reward(self):
        environment = ReplayEnvironment(synthetic_trajectory("flat", seconds=180, pattern="runner"))
        observation = environment.reset()
        total = 0.0
        while observation is not None:
            result = environment.step(0)
            total += result.reward
            observation = result.observation
        self.assertAlmostEqual(total, 0.0, places=7)

    def test_counterfactuals_are_complete_diverse_and_deterministic(self):
        trajectory = synthetic_trajectory("counterfactual", seconds=600, pattern="runner")
        first = generate_counterfactuals(trajectory, EnvironmentConfig())
        second = generate_counterfactuals(trajectory, EnvironmentConfig())
        self.assertEqual(len(first), 8)
        self.assertEqual(
            {episode.variant_kind for episode in first},
            {
                "fixed-000", "fixed-025", "fixed-050", "fixed-075", "fixed-100",
                "sticky-short", "sticky-medium", "sticky-long",
            },
        )
        for left, right in zip(first, second):
            self.assertTrue(left.complete)
            self.assertTrue(left.dones[-1])
            np.testing.assert_array_equal(left.actions, right.actions)
        fixed = {episode.variant_kind: episode for episode in first}
        self.assertAlmostEqual(float(fixed["fixed-000"].rewards.sum()), 0.0, places=7)
        self.assertGreater(float(fixed["fixed-100"].rewards.sum()), 0.0)

    def test_forward_evaluation_is_diagnostic_not_reward_shaping(self):
        trajectory = synthetic_trajectory("forward", seconds=600, pattern="runner")
        variants = generate_counterfactuals(trajectory, EnvironmentConfig())
        live = next(item for item in variants if item.variant_kind == "fixed-050")
        live.variant_kind = "live-greedy"
        record = build_forward_evaluation(
            trajectory, live, variants, EnvironmentConfig()
        )
        self.assertTrue(record["causal_frozen_policy"])
        self.assertTrue(record["evaluated_before_campaign_admission"])
        self.assertTrue(record["diagnostics_are_not_training_rewards"])
        self.assertGreater(record["maximum_mark_upside_pct"], 0)

    def test_live_session_keeps_learning_after_exit_and_closes_once(self):
        from rl_trader.live import LivePaperSession
        from rl_trader.model import RecurrentDistributionalQ

        trajectory = synthetic_trajectory("live-session", seconds=90, pattern="chop")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            replay = PersistentReplayBuffer(root / "replay")
            model = RecurrentDistributionalQ(
                len(trajectory.feature_names), len(POSITION_FEATURE_NAMES), 5,
                AgentConfig(feature_hidden=16, recurrent_hidden=24, position_hidden=8,
                            quantiles=7),
            )
            session = LivePaperSession(
                trajectory.campaign_id, model, replay, root / "actions.jsonl",
                policy_version="test", epsilon=1.0,
            )
            actions = 0
            for index in range(len(trajectory.timestamps_ms)):
                action = session.ingest(MarketFrame(
                    int(trajectory.timestamps_ms[index]), trajectory.features[index],
                    float(trajectory.mark_prices_usd[index]),
                    float(trajectory.buy_prices_usd[index]),
                    float(trajectory.sell_prices_usd[index]),
                    float(trajectory.token_reserves[index]),
                    float(trajectory.quote_reserves_usd[index]),
                    bool(trajectory.executable_buy[index]),
                    bool(trajectory.executable_sell[index]), True,
                ))
                actions += action is not None
            self.assertEqual(len(replay), 0)
            prepared = session.prepare_retirement()
            self.assertIsNotNone(prepared)
            self.assertEqual(len(replay), 0)
            episode = session.commit_retirement(prepared)
            session.publish_retirement(prepared)
            self.assertEqual(actions, 3)
            self.assertIsNotNone(episode)
            self.assertTrue(episode.complete)
            self.assertEqual(len(episode.actions), 3)
            self.assertEqual(len(episode.rewards), 3)
            self.assertTrue(episode.dones[-1])
            self.assertTrue(replay.get(f"live-{trajectory.campaign_id}").complete)
            self.assertIsNone(session.prepare_retirement())


if __name__ == "__main__":
    unittest.main()
