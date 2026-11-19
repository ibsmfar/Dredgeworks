from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from rl_trader.config import EnvironmentConfig
from rl_trader.scaler import FeatureScaler
from rl_trader.synthetic import synthetic_trajectory
from rl_trader.trajectory import TrajectoryStore
from rl_trader.v2.data import prepare_split
from rl_trader.v2.config import PPOConfig
from rl_trader.v2.ppo import (
    PPOTrainer,
    auxiliary_targets,
    auxiliary_targets_with_mask,
    rollout,
)
from rl_trader.v2.training import _best_single_trade_return


class V2Tests(unittest.TestCase):
    def test_auxiliary_targets_are_future_labels_not_inputs(self) -> None:
        trajectory = synthetic_trajectory("future-target", seconds=360, pattern="runner")
        targets = auxiliary_targets(trajectory, EnvironmentConfig(), (1, 4, 10))
        self.assertEqual(targets.shape[1], 9)
        self.assertTrue(np.all(targets[:, 0] >= 0.0))
        self.assertTrue(np.all(targets[:, 1] >= 0.0))
        self.assertTrue(np.all(targets[:, 2] >= 0.0))
        self.assertEqual(trajectory.features.shape[1], 135)

    def test_incomplete_auxiliary_horizons_are_masked(self) -> None:
        trajectory = synthetic_trajectory("future-mask", seconds=90, pattern="runner")
        targets, mask = auxiliary_targets_with_mask(
            trajectory, EnvironmentConfig(), (1, 4, 10)
        )
        self.assertTrue(np.all(mask[-1, :3] == 1.0))
        self.assertTrue(np.all(mask[-1, 3:] == 0.0))
        self.assertTrue(np.all(targets[-1, 3:] == 0.0))
        self.assertTrue(np.all(mask[0, :3] == 1.0))
        self.assertTrue(np.all(mask[:, 3:] == 0.0))

    def test_executable_single_trade_ceiling_detects_runner(self) -> None:
        trajectory = synthetic_trajectory("single-trade", seconds=360, pattern="runner")
        result, buy_index, sell_index = _best_single_trade_return(
            trajectory, EnvironmentConfig()
        )
        self.assertGreater(result, 0.0)
        self.assertIsNotNone(buy_index)
        self.assertIsNotNone(sell_index)
        self.assertLess(buy_index, sell_index)

    def test_ppo_update_is_finite_and_changes_weights(self) -> None:
        trajectories = [
            synthetic_trajectory("v2-runner", seconds=360, pattern="runner"),
            synthetic_trajectory(
                "v2-rug", seconds=360, pattern="rug", start_ms=1_800_001_000_000
            ),
        ]
        scaler = FeatureScaler.fit(trajectories)
        with tempfile.TemporaryDirectory() as directory:
            trainer = PPOTrainer(
                len(scaler.feature_names), scaler, Path(directory), device="cpu"
            )
            before = next(trainer.model.parameters()).detach().clone()
            metrics = trainer.update(trainer.collect(trajectories))
            after = next(trainer.model.parameters()).detach()
            self.assertTrue(all(np.isfinite(value) for value in metrics.values()))
            self.assertFalse(torch.equal(before, after))

    def test_rollout_preserves_recurrent_state_at_each_decision(self) -> None:
        trajectory = synthetic_trajectory("v2-memory", seconds=360, pattern="runner")
        scaler = FeatureScaler.fit([trajectory])
        with tempfile.TemporaryDirectory() as directory:
            trainer = PPOTrainer(
                len(scaler.feature_names), scaler, Path(directory), device="cpu"
            )
            episode = rollout(
                trajectory, trainer.model, scaler, trainer.environment,
                trainer.config, trainer.device, deterministic=True,
            )
            self.assertTrue(np.all(episode.recurrent_h[0] == 0.0))
            self.assertTrue(np.all(episode.recurrent_c[0] == 0.0))
            self.assertGreater(float(np.abs(episode.recurrent_h[1:]).sum()), 0.0)
            self.assertGreater(float(np.abs(episode.recurrent_c[1:]).sum()), 0.0)

    def test_untrained_deterministic_policy_is_flat(self) -> None:
        trajectory = synthetic_trajectory("v2-neutral", seconds=360, pattern="rug")
        scaler = FeatureScaler.fit([trajectory])
        with tempfile.TemporaryDirectory() as directory:
            trainer = PPOTrainer(
                len(scaler.feature_names), scaler, Path(directory), device="cpu"
            )
            episode = rollout(
                trajectory, trainer.model, scaler, trainer.environment,
                trainer.config, trainer.device, deterministic=True,
            )
            self.assertTrue(np.all(episode.actions == 0))
            self.assertAlmostEqual(float(episode.rewards.sum()), 0.0, places=7)

    def test_market_representation_transfers_without_policy(self) -> None:
        trajectory = synthetic_trajectory("v2-transfer", seconds=90, pattern="runner")
        scaler = FeatureScaler.fit([trajectory])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = PPOTrainer(
                len(scaler.feature_names), scaler, root / "source",
                ppo_config=PPOConfig(policy_uses_auxiliary_forecasts=False),
                device="cpu",
            )
            with torch.no_grad():
                source.model.feature_encoder[0].weight.fill_(0.123)
            checkpoint = source.save(root / "source.pt")
            target = PPOTrainer(
                len(scaler.feature_names), scaler, root / "target", device="cpu"
            )
            target.load_market_representation(checkpoint)
            self.assertTrue(torch.allclose(
                target.model.feature_encoder[0].weight,
                source.model.feature_encoder[0].weight,
            ))
            self.assertTrue(torch.all(target.model.policy[-1].weight == 0.0))

    def test_policy_gradients_do_not_rewrite_detached_market_encoder(self) -> None:
        trajectories = [
            synthetic_trajectory("detach-runner", seconds=180, pattern="runner"),
            synthetic_trajectory(
                "detach-rug", seconds=180, pattern="rug", start_ms=1_800_002_000_000
            ),
        ]
        scaler = FeatureScaler.fit(trajectories)
        with tempfile.TemporaryDirectory() as directory:
            trainer = PPOTrainer(
                len(scaler.feature_names), scaler, Path(directory),
                ppo_config=PPOConfig(auxiliary_coefficient=0.0), device="cpu",
            )
            encoder_before = trainer.model.feature_encoder[0].weight.detach().clone()
            policy_before = trainer.model.policy[-1].weight.detach().clone()
            trainer.update(trainer.collect(trajectories))
            self.assertTrue(torch.equal(
                encoder_before, trainer.model.feature_encoder[0].weight.detach()
            ))
            self.assertFalse(torch.equal(
                policy_before, trainer.model.policy[-1].weight.detach()
            ))

    def test_split_is_chronological_and_mint_disjoint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = TrajectoryStore(root / "market")
            for index in range(20):
                trajectory = synthetic_trajectory(
                    f"campaign-{index:02d}", seconds=90,
                    pattern=("runner" if index % 2 else "rug"),
                    start_ms=1_800_000_000_000 + index * 1_000_000,
                )
                if index in (16, 19):
                    trajectory.mint = "mint-campaign-00"
                store.put(trajectory)
            store.close()
            prepare_split(root / "market", root / "prepared")
            manifest = json.loads((root / "prepared" / "split.json").read_text())
            reopened = TrajectoryStore(root / "market")
            mints = {
                partition: {reopened.get(identifier).mint for identifier in identifiers}
                for partition, identifiers in manifest["partitions"].items()
            }
            self.assertFalse(mints["train"] & mints["validation"])
            self.assertFalse(mints["train"] & mints["test"])
            self.assertFalse(mints["validation"] & mints["test"])
            self.assertEqual(len(manifest["excluded_later_repeats"]), 2)
            audit = json.loads((root / "prepared" / "campaign_audit.json").read_text())
            self.assertNotIn("test", {row["partition"] for row in audit})
            reopened.close()

    def test_prepared_split_cannot_be_silently_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = TrajectoryStore(root / "market")
            for index in range(12):
                store.put(synthetic_trajectory(
                    f"immutable-{index:02d}", seconds=90,
                    pattern=("runner" if index % 2 else "rug"),
                    start_ms=1_800_000_000_000 + index * 1_000_000,
                ))
            store.close()
            prepare_split(root / "market", root / "prepared")
            with self.assertRaisesRegex(ValueError, "already exists"):
                prepare_split(root / "market", root / "prepared")


if __name__ == "__main__":
    unittest.main()
