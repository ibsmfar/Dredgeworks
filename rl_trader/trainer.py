from __future__ import annotations

import json
import hashlib
import os
import random
import shutil
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import torch
from torch import Tensor

from .config import AgentConfig, EnvironmentConfig
from .contracts import Trajectory
from .environment import POSITION_FEATURE_NAMES, ReplayEnvironment
from .model import RecurrentDistributionalQ
from .replay import ExperienceEpisode, PersistentReplayBuffer
from .scaler import FeatureScaler

TRAINER_SEMANTICS_VERSION = "recurrent-real-burnin-v2"


def choose_device(requested: str = "auto") -> torch.device:
    if requested != "auto":
        return torch.device(requested)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


@torch.no_grad()
def rollout_episode(
    trajectory: Trajectory,
    model: RecurrentDistributionalQ,
    environment_config: EnvironmentConfig,
    *,
    epsilon: float,
    policy_version: str,
    device: torch.device,
    rng: random.Random,
    scaler: FeatureScaler | None = None,
    diagnostics: dict | None = None,
) -> ExperienceEpisode:
    environment = ReplayEnvironment(trajectory, environment_config, track_equity_path=diagnostics is not None)
    observation = environment.reset()
    if observation is None:
        raise ValueError("trajectory is shorter than one decision interval")
    model.eval()
    hidden = None
    blocks: list[np.ndarray] = []
    positions: list[np.ndarray] = []
    actions: list[int] = []
    rewards: list[float] = []
    dones: list[bool] = []
    equity_path = [environment_config.starting_equity_usd]
    traded_usd = 0.0
    trade_notionals: list[float] = []
    paper_buys = paper_sells = 0
    while observation is not None:
        model_block = scaler.transform(observation.frame_block) if scaler else observation.frame_block
        frame = torch.from_numpy(model_block).to(device=device, dtype=torch.float32)
        position = torch.from_numpy(observation.position_state).to(device=device, dtype=torch.float32)
        greedy, hidden, _ = model.greedy_action(frame, position, hidden)
        action = rng.randrange(environment.action_count) if rng.random() < epsilon else greedy
        blocks.append(observation.frame_block.copy())
        positions.append(observation.position_state.copy())
        tokens_before = environment.tokens if diagnostics is not None else None
        result = environment.step(action)
        if diagnostics is not None:
            equity_path.extend(result.info["equity_path"])
            traded_usd += result.info["traded_usd"]
            if result.info["traded_usd"] > 0:
                trade_notionals.append(float(result.info["traded_usd"]))
                paper_buys += int(environment.tokens > tokens_before)
                paper_sells += int(environment.tokens < tokens_before)
        actions.append(action)
        rewards.append(result.reward)
        dones.append(result.done)
        observation = result.observation
    episode = ExperienceEpisode(
        episode_id=f"{trajectory.campaign_id}-{uuid.uuid4().hex[:12]}",
        campaign_id=trajectory.campaign_id,
        policy_version=policy_version,
        frame_blocks=np.stack(blocks),
        position_states=np.stack(positions),
        actions=np.asarray(actions, dtype=np.int64),
        rewards=np.asarray(rewards, dtype=np.float32),
        dones=np.asarray(dones, dtype=np.bool_),
        complete=True,
        variant_kind="policy-rollout" if epsilon == 0 else "policy-exploratory",
    )
    episode.validate()
    if diagnostics is not None:
        curve = np.asarray(equity_path, dtype=np.float64)
        high = np.maximum.accumulate(curve)
        diagnostics.update(maximum_drawdown=float(np.min(curve / np.maximum(high, 1e-12) - 1)),
                           minimum_equity_usd=float(curve.min()), traded_usd=traded_usd,
                           final_equity_usd=float(curve[-1]),
                           terminal_cash_usd=float(environment.cash),
                           paper_trade_count=len(trade_notionals),
                           paper_buy_count=paper_buys, paper_sell_count=paper_sells,
                           maximum_trade_notional_usd=max(trade_notionals, default=0.),
                           mean_trade_notional_usd=float(np.mean(trade_notionals)) if trade_notionals else 0.,
                           terminal_inventory_mark_only=result.info.get("terminal_inventory_mark_only", False),
                           terminal_inventory_value_usd=result.info.get("terminal_inventory_value_usd", 0.))
    return episode


class Trainer:
    def __init__(
        self,
        feature_count: int,
        environment_config: EnvironmentConfig,
        agent_config: AgentConfig,
        replay: PersistentReplayBuffer,
        output_dir: Path,
        device: str = "auto",
        scaler: FeatureScaler | None = None,
    ) -> None:
        environment_config.validate()
        agent_config.validate()
        self.environment_config = environment_config
        self.config = agent_config
        self.replay = replay
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.device = choose_device(device)
        self.scaler = scaler
        random.seed(agent_config.random_seed)
        np.random.seed(agent_config.random_seed)
        torch.manual_seed(agent_config.random_seed)
        self.rng = random.Random(agent_config.random_seed)
        args = (feature_count, len(POSITION_FEATURE_NAMES), len(environment_config.exposure_levels), agent_config)
        self.online = RecurrentDistributionalQ(*args).to(self.device)
        self.target = RecurrentDistributionalQ(*args).to(self.device)
        self.target.load_state_dict(self.online.state_dict())
        self.target.eval()
        self.optimizer = torch.optim.AdamW(self.online.parameters(), lr=agent_config.learning_rate)
        self.step_count = 0
        self.training_ledger = self.output_dir / "training_ledger.jsonl"
        self.admission_ledger = self.output_dir / "episode_admissions.jsonl"

    def load_checkpoint(self, path: Path) -> dict:
        """Resume model, target, optimizer, and optimizer-step state exactly."""
        checkpoint = torch.load(Path(path), map_location=self.device, weights_only=False)
        if checkpoint.get("trainer_semantics_version") != TRAINER_SEMANTICS_VERSION:
            raise ValueError("checkpoint predates corrected recurrent training semantics; start a fresh run")
        expected = self.online.architecture()
        if checkpoint.get("architecture") != expected:
            raise ValueError(
                f"checkpoint architecture {checkpoint.get('architecture')} does not match {expected}"
            )
        saved_agent = checkpoint.get("agent_config", {})
        saved_environment = checkpoint.get("environment_config", {})
        if saved_agent != asdict(self.config):
            raise ValueError("checkpoint agent configuration does not match this trainer")
        if saved_environment != asdict(self.environment_config):
            raise ValueError("checkpoint environment configuration does not match this trainer")
        absent = set(checkpoint.get("replay_episode_ids", ())) - set(self.replay.ids())
        if absent:
            raise ValueError(
                "checkpoint references replay episodes that are now absent: "
                + ",".join(sorted(absent))
            )
        self.online.load_state_dict(checkpoint["online"])
        self.target.load_state_dict(checkpoint["target"])
        self.optimizer.load_state_dict(checkpoint["optimizer"])
        self.step_count = int(checkpoint["optimizer_step"])
        if "trainer_rng_state" in checkpoint:
            self.rng.setstate(checkpoint["trainer_rng_state"])
        return checkpoint

    def collect_rollouts(
        self,
        trajectories: Iterable[Trajectory],
        epsilon: float,
        policy_version: str | None = None,
    ) -> int:
        version = policy_version or f"optimizer-step-{self.step_count}"
        count = 0
        for trajectory in trajectories:
            try:
                episode = rollout_episode(
                    trajectory,
                    self.online,
                    self.environment_config,
                    epsilon=epsilon,
                    policy_version=version,
                    device=self.device,
                    rng=self.rng,
                    scaler=self.scaler,
                )
            except ValueError as error:
                if "shorter than one decision" in str(error):
                    continue
                raise
            self.replay.add(episode, priority=1.0)
            count += 1
        return count

    def train_step(self, *, importance_beta: float | None = None) -> dict[str, float]:
        if len(self.replay) == 0:
            raise ValueError("cannot train with an empty replay buffer")
        sampled = self.replay.sample(
            self.config.batch_size,
            alpha=self.config.priority_alpha,
            beta=(self.config.importance_beta if importance_beta is None else importance_beta),
            rng=self.rng,
        )
        batch = self._sample_chunks(sampled)
        frames, positions, actions, rewards, dones, valid, weights, episode_ids = batch
        self.online.train()
        quantiles = self._sequence_quantiles(self.online, frames, positions, valid)
        learning_start = self.config.burn_in_steps
        learning_end = learning_start + self.config.unroll_steps
        prediction_all = quantiles.gather(
            2,
            actions[..., None, None].expand(-1, -1, 1, self.config.quantiles),
        ).squeeze(2)
        prediction = prediction_all[:, learning_start:learning_end]

        with torch.no_grad():
            # The network has no dropout: reuse the same online predictions for
            # Double-Q action selection instead of another recurrent forward.
            online_next = quantiles.detach()
            target_next = self._sequence_quantiles(self.target, frames, positions, valid)
            target_values = torch.zeros_like(prediction)
            for offset in range(self.config.unroll_steps):
                index = learning_start + offset
                accumulated = torch.zeros(frames.shape[0], device=self.device)
                alive = torch.ones(frames.shape[0], dtype=torch.bool, device=self.device)
                discount = 1.0
                bootstrap_index = index
                for horizon in range(self.config.n_step):
                    reward_index = index + horizon
                    if reward_index >= rewards.shape[1]:
                        alive[:] = False
                        break
                    accumulated += alive * discount * rewards[:, reward_index]
                    alive &= ~dones[:, reward_index]
                    discount *= self.config.discount
                    bootstrap_index = reward_index + 1
                target_values[:, offset] = accumulated[:, None]
                if bootstrap_index < online_next.shape[1]:
                    next_action = online_next[:, bootstrap_index].mean(dim=-1).argmax(dim=-1)
                    bootstrap = target_next[:, bootstrap_index].gather(
                        1,
                        next_action[:, None, None].expand(-1, 1, self.config.quantiles),
                    ).squeeze(1)
                    target_values[:, offset] += alive[:, None] * discount * bootstrap

        mask = valid[:, learning_start:learning_end]
        loss_by_item = quantile_huber_loss(prediction, target_values)
        weighted = loss_by_item * mask * weights[:, None]
        loss = weighted.sum() / (mask * weights[:, None]).sum().clamp_min(1.0)
        if not torch.isfinite(loss):
            raise FloatingPointError("non-finite training loss; optimizer was not stepped")
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        gradient_norm = torch.nn.utils.clip_grad_norm_(self.online.parameters(), self.config.gradient_clip)
        if not torch.isfinite(gradient_norm):
            self.optimizer.zero_grad(set_to_none=True)
            raise FloatingPointError("non-finite gradient; optimizer was not stepped")
        self.optimizer.step()
        self.step_count += 1
        if self.step_count % self.config.target_update_steps == 0:
            self.target.load_state_dict(self.online.state_dict())

        with torch.no_grad():
            td = (target_values.mean(dim=-1) - prediction.mean(dim=-1)).abs() * mask
            priorities: dict[str, float] = {}
            for row, episode_id in enumerate(episode_ids):
                priorities[episode_id] = max(priorities.get(episode_id, 0.0), float(td[row].max().item()))
            self.replay.update_priorities(priorities)
        metrics = {
            "optimizer_step": float(self.step_count),
            "loss": float(loss.item()),
            "gradient_norm": float(gradient_norm),
            "mean_abs_td": float(td.sum().item() / mask.sum().clamp_min(1).item()),
            "importance_beta": float(
                self.config.importance_beta if importance_beta is None else importance_beta
            ),
            "device": str(self.device),
        }
        self._append_jsonl(self.training_ledger, {
            "event": "optimizer_step",
            "optimizer_step": self.step_count,
            "sampled_episode_ids": episode_ids,
            "sampled_chunks": self._last_sampled_chunks,
            "metrics": metrics,
            "recorded_at_unix": time.time(),
        })
        if self.step_count % self.config.checkpoint_steps == 0:
            self.save_recovery_checkpoint(metrics)
        return metrics

    def _sequence_quantiles(self, model, frames, positions, valid):
        """Warm memory on real burn-in only; padding must never change state.

        Replay chunks near campaign start have fewer real burn-in observations.
        Grouping by left-padding length preserves batching without inventing
        synthetic market seconds. Burn-in restores state but has no gradients.
        This is still truncated recurrent replay, not exact full-history replay.
        """
        if torch.any(valid.sum(dim=1) == 0):
            raise ValueError("recurrent batch contains an entirely padded sequence")
        prefixes = valid.to(torch.int64).argmax(dim=1)
        result = frames.new_zeros((frames.shape[0], frames.shape[1],
                                   model.action_count, model.quantile_count))
        for prefix in torch.unique(prefixes).tolist():
            indices = torch.nonzero(prefixes == prefix, as_tuple=False).flatten()
            group_frames = frames.index_select(0, indices)[:, prefix:]
            group_positions = positions.index_select(0, indices)[:, prefix:]
            burn = max(0, self.config.burn_in_steps - prefix)
            hidden = None
            outputs = []
            if burn:
                with torch.no_grad():
                    warm, hidden = model(group_frames[:, :burn], group_positions[:, :burn])
                outputs.append(warm)
            remaining, _ = model(group_frames[:, burn:], group_positions[:, burn:], hidden)
            outputs.append(remaining)
            unpadded = torch.cat(outputs, dim=1)
            padded = torch.cat((result.new_zeros((len(indices), prefix, model.action_count,
                                                  model.quantile_count)), unpadded), dim=1)
            result = result.index_copy(0, indices, padded)
        return result

    def _choose_chunk_origin(self, maximum_origin: int) -> int:
        return self.rng.randint(0, maximum_origin) if maximum_origin else 0

    def _sample_chunks(self, sampled: list[tuple[ExperienceEpisode, float]]):
        total = self.config.burn_in_steps + self.config.unroll_steps + self.config.n_step
        example = sampled[0][0]
        block_seconds = example.frame_blocks.shape[1]
        feature_count = example.frame_blocks.shape[2]
        position_count = example.position_states.shape[1]
        size = len(sampled)
        frames = np.zeros((size, total, block_seconds, feature_count), dtype=np.float32)
        positions = np.zeros((size, total, position_count), dtype=np.float32)
        actions = np.zeros((size, total), dtype=np.int64)
        rewards = np.zeros((size, total), dtype=np.float32)
        dones = np.ones((size, total), dtype=np.bool_)
        valid = np.zeros((size, total), dtype=np.float32)
        weights = np.asarray([weight for _, weight in sampled], dtype=np.float32)
        episode_ids: list[str] = []
        self._last_sampled_chunks = []
        for row, (episode, _) in enumerate(sampled):
            if episode.frame_blocks.shape[1:] != (block_seconds, feature_count):
                raise ValueError("replay buffer mixes incompatible feature schemas")
            maximum_origin = max(0, len(episode.actions) - self.config.unroll_steps)
            origin = self._choose_chunk_origin(maximum_origin)
            self._last_sampled_chunks.append(dict(episode_id=episode.episode_id,
                origin=origin, decisions=len(episode.actions),
                gradient_end=min(len(episode.actions), origin + self.config.unroll_steps),
                actions=episode.actions[origin:origin+self.config.unroll_steps].tolist()))
            source_start = max(0, origin - self.config.burn_in_steps)
            prefix = self.config.burn_in_steps - (origin - source_start)
            source_end = min(
                len(episode.actions),
                origin + self.config.unroll_steps + self.config.n_step,
            )
            length = source_end - source_start
            target = slice(prefix, prefix + length)
            frames[row, target] = episode.frame_blocks[source_start:source_end]
            positions[row, target] = episode.position_states[source_start:source_end]
            actions[row, target] = episode.actions[source_start:source_end]
            rewards[row, target] = episode.rewards[source_start:source_end]
            dones[row, target] = episode.dones[source_start:source_end]
            valid[row, target] = 1.0
            episode_ids.append(episode.episode_id)
        if self.scaler:
            frames = self.scaler.transform(frames)
        to_tensor = lambda value, dtype=None: torch.as_tensor(value, dtype=dtype, device=self.device)
        return (
            to_tensor(frames, torch.float32),
            to_tensor(positions, torch.float32),
            to_tensor(actions, torch.long),
            to_tensor(rewards, torch.float32),
            to_tensor(dones, torch.bool),
            to_tensor(valid, torch.float32),
            to_tensor(weights, torch.float32),
            episode_ids,
        )

    def save_checkpoint(self, path: Path, metrics: dict[str, Any] | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        torch.save(
            {
                "trainer_semantics_version": TRAINER_SEMANTICS_VERSION,
                "online": self.online.state_dict(),
                "target": self.target.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "optimizer_step": self.step_count,
                "agent_config": asdict(self.config),
                "environment_config": asdict(self.environment_config),
                "architecture": self.online.architecture(),
                "replay_episode_ids": self.replay.ids(),
                "trainer_rng_state": self.rng.getstate(),
                "metrics": metrics or {},
                "saved_at_unix": time.time(),
            },
            temporary,
        )
        shutil.move(temporary, path)
        manifest = path.with_suffix(path.suffix + ".json")
        manifest.write_text(json.dumps({
            "trainer_semantics_version": TRAINER_SEMANTICS_VERSION,
            "checkpoint": path.name,
            "optimizer_step": self.step_count,
            "agent_config": asdict(self.config),
            "environment_config": asdict(self.environment_config),
            "architecture": self.online.architecture(),
            "replay_episode_ids": self.replay.ids(),
            "metrics": metrics or {},
        }, indent=2, sort_keys=True) + "\n")
        return path

    def ensure_genesis_checkpoint(self) -> Path:
        path = self.output_dir / "recovery" / "genesis.pt"
        if not path.exists():
            self.save_checkpoint(path, {"reason": "clean_initial_state"})
        return path

    def save_recovery_checkpoint(self, metrics: dict[str, Any] | None = None) -> Path:
        directory = self.output_dir / "recovery"
        path = directory / f"checkpoint-{self.step_count:09d}.pt"
        self.save_checkpoint(path, metrics)
        checkpoints = sorted(directory.glob("checkpoint-*.pt"))
        for stale in checkpoints[:-50]:
            stale.unlink(missing_ok=True)
            stale.with_suffix(stale.suffix + ".json").unlink(missing_ok=True)
        return path

    def save_pre_admission_checkpoint(self, campaign_id: str) -> Path:
        directory = self.output_dir / "recovery"
        digest = hashlib.sha256(campaign_id.encode()).hexdigest()[:12]
        path = directory / (
            f"pre-admission-{self.step_count:09d}-{time.time_ns()}-{digest}.pt"
        )
        self.save_checkpoint(path, {
            "reason": "before_episode_admission",
            "campaign_id": campaign_id,
        })
        checkpoints = sorted(
            directory.glob("pre-admission-*.pt"), key=lambda item: item.stat().st_mtime
        )
        for stale in checkpoints[:-50]:
            stale.unlink(missing_ok=True)
            stale.with_suffix(stale.suffix + ".json").unlink(missing_ok=True)
        return path

    def record_episode_admission(
        self,
        episodes: Iterable[ExperienceEpisode],
        trajectory_path: Path,
        recovery_checkpoint: Path,
        admission_id: str,
    ) -> None:
        episodes = list(episodes)
        if not episodes:
            raise ValueError("cannot record an empty admission")
        self._append_jsonl(self.admission_ledger, {
            "event": "campaign_package_committed",
            "admission_id": admission_id,
            "episode_ids": [episode.episode_id for episode in episodes],
            "variant_kinds": [episode.variant_kind for episode in episodes],
            "campaign_id": episodes[0].campaign_id,
            "policy_version": episodes[0].policy_version,
            "episode_count": len(episodes),
            "decisions_per_episode": [len(episode.actions) for episode in episodes],
            "trajectory_path": str(trajectory_path),
            "trajectory_sha256": hashlib.sha256(Path(trajectory_path).read_bytes()).hexdigest(),
            "recovery_checkpoint": str(recovery_checkpoint),
            "optimizer_step_before_first_possible_use": self.step_count,
            "recorded_at_unix": time.time(),
        })

    @staticmethod
    def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def quantile_huber_loss(prediction: Tensor, target: Tensor, kappa: float = 1.0) -> Tensor:
    """QR-DQN loss reduced over predicted and target quantiles."""
    if prediction.shape != target.shape:
        raise ValueError("prediction and target quantile tensors must have equal shape")
    quantiles = prediction.shape[-1]
    delta = target.unsqueeze(-2) - prediction.unsqueeze(-1)
    absolute = delta.abs()
    huber = torch.where(absolute <= kappa, 0.5 * delta.square(), kappa * (absolute - 0.5 * kappa))
    tau = ((torch.arange(quantiles, device=prediction.device, dtype=prediction.dtype) + 0.5)
           / quantiles).view(1, 1, quantiles, 1)
    weight = (tau - (delta.detach() < 0).to(prediction.dtype)).abs()
    return (weight * huber / kappa).mean(dim=(-2, -1))
