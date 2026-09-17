from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    import torch
except ImportError:
    torch = None


@unittest.skipIf(torch is None, "PyTorch is not installed")
class ModelTests(unittest.TestCase):
    def test_left_padding_does_not_change_recurrent_state(self):
        from rl_trader.config import AgentConfig, EnvironmentConfig
        from rl_trader.environment import POSITION_FEATURE_NAMES
        from rl_trader.replay import PersistentReplayBuffer
        from rl_trader.trainer import Trainer

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            trainer = Trainer(5, EnvironmentConfig(),
                AgentConfig(feature_hidden=8, recurrent_hidden=12, position_hidden=4,
                            quantiles=7, burn_in_steps=2),
                PersistentReplayBuffer(root / "replay"), root / "models", "cpu")
            frames = torch.randn(2, 5, 3, 5)
            positions = torch.randn(2, 5, len(POSITION_FEATURE_NAMES))
            valid = torch.tensor([[0, 0, 1, 1, 1], [0, 1, 1, 1, 1]], dtype=torch.float32)
            outputs = trainer._sequence_quantiles(trainer.online, frames, positions, valid)
            for row, prefix in enumerate((2, 1)):
                expected, _ = trainer.online(frames[row:row+1, prefix:], positions[row:row+1, prefix:])
                self.assertTrue(torch.allclose(outputs[row:row+1, prefix:], expected, atol=1e-6))
            frames[:, 0] = 1e6
            repeated = trainer._sequence_quantiles(trainer.online, frames, positions, valid)
            self.assertTrue(torch.allclose(outputs, repeated, atol=1e-6))
            frames = frames.detach().requires_grad_(True)
            outputs = trainer._sequence_quantiles(trainer.online, frames, positions, valid)
            outputs[:, 2:].sum().backward()
            self.assertEqual(float(frames.grad[:, :2].abs().sum()), 0.0)
            self.assertGreater(float(frames.grad[:, 2:].abs().sum()), 0.0)

    def test_chunk_sampler_can_learn_the_first_campaign_decision(self):
        import numpy as np

        from rl_trader.config import AgentConfig, EnvironmentConfig
        from rl_trader.environment import POSITION_FEATURE_NAMES
        from rl_trader.replay import ExperienceEpisode, PersistentReplayBuffer
        from rl_trader.trainer import Trainer

        class FirstOrigin:
            @staticmethod
            def randint(_minimum, _maximum):
                return 0

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = AgentConfig(
                batch_size=1, burn_in_steps=4, unroll_steps=10, n_step=3
            )
            trainer = Trainer(
                5, EnvironmentConfig(), config,
                PersistentReplayBuffer(root / "replay"), root / "models", "cpu",
            )
            trainer.rng = FirstOrigin()
            actions = np.arange(20, dtype=np.int64) % 5
            episode = ExperienceEpisode(
                "first-decision", "campaign", "policy",
                np.zeros((20, 30, 5), np.float32),
                np.zeros((20, len(POSITION_FEATURE_NAMES)), np.float32),
                actions, np.zeros(20, np.float32),
                np.asarray([False] * 19 + [True]), complete=True,
            )
            batch = trainer._sample_chunks([(episode, 1.0)])
            sampled_actions = batch[2].cpu().numpy()[0]
            valid = batch[5].cpu().numpy()[0]
            self.assertTrue(np.all(valid[:config.burn_in_steps] == 0))
            self.assertEqual(
                sampled_actions[config.burn_in_steps], actions[0]
            )
            self.assertEqual(valid[config.burn_in_steps], 1.0)

    def test_network_and_quantile_loss_shapes(self):
        from rl_trader.config import AgentConfig
        from rl_trader.model import RecurrentDistributionalQ
        from rl_trader.trainer import quantile_huber_loss

        config = AgentConfig(feature_hidden=16, recurrent_hidden=24, position_hidden=8, quantiles=7)
        model = RecurrentDistributionalQ(11, 7, 5, config)
        frames = torch.zeros(2, 4, 30, 11)
        positions = torch.zeros(2, 4, 7)
        output, _ = model(frames, positions)
        self.assertEqual(tuple(output.shape), (2, 4, 5, 7))
        loss = quantile_huber_loss(output[:, :, 0], torch.ones(2, 4, 7))
        self.assertEqual(tuple(loss.shape), (2, 4))
        self.assertTrue(torch.isfinite(loss).all())

    def test_checkpoint_restores_optimizer_step_and_predictions(self):
        import numpy as np

        from rl_trader.config import AgentConfig, EnvironmentConfig
        from rl_trader.environment import POSITION_FEATURE_NAMES
        from rl_trader.replay import ExperienceEpisode, PersistentReplayBuffer
        from rl_trader.trainer import Trainer

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = AgentConfig(batch_size=1, burn_in_steps=1, unroll_steps=2, n_step=1)
            replay = PersistentReplayBuffer(root / "replay")
            first = Trainer(5, EnvironmentConfig(), config, replay, root / "models", "cpu")
            first.step_count = 19
            frames = torch.randn(1, 2, 30, 5)
            positions = torch.randn(1, 2, len(POSITION_FEATURE_NAMES))
            with torch.no_grad():
                expected, _ = first.online(frames, positions)
            path = first.save_checkpoint(root / "models" / "latest.pt")

            second = Trainer(5, EnvironmentConfig(), config, replay, root / "models", "cpu")
            second.load_checkpoint(path)
            with torch.no_grad():
                actual, _ = second.online(frames, positions)
            self.assertEqual(second.step_count, 19)
            self.assertTrue(torch.equal(expected, actual))

            episode = ExperienceEpisode(
                "committed", "campaign", "policy",
                np.zeros((4, 30, 5), np.float32),
                np.zeros((4, len(POSITION_FEATURE_NAMES)), np.float32),
                np.zeros(4, np.int64), np.zeros(4, np.float32),
                np.asarray([False, False, False, True]), complete=True,
            )
            replay.add(episode)
            guarded = first.save_checkpoint(root / "models" / "guarded.pt")
            replay.delete(episode.episode_id)
            with self.assertRaisesRegex(ValueError, "episodes that are now absent"):
                second.load_checkpoint(guarded)


if __name__ == "__main__":
    unittest.main()
