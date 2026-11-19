from __future__ import annotations

import json
import math
import random
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import torch
import torch.nn.functional as functional
from torch import Tensor

from ..config import EnvironmentConfig
from ..contracts import Trajectory
from ..environment import POSITION_FEATURE_NAMES, ReplayEnvironment
from ..scaler import FeatureScaler
from ..trainer import choose_device
from .config import PPOConfig
from .model import RecurrentActorCritic


@dataclass
class PolicyEpisode:
    campaign_id: str
    frame_blocks: np.ndarray
    position_states: np.ndarray
    actions: np.ndarray
    rewards: np.ndarray
    old_log_probabilities: np.ndarray
    old_values: np.ndarray
    advantages: np.ndarray
    returns: np.ndarray
    auxiliary_targets: np.ndarray
    auxiliary_mask: np.ndarray
    auxiliary_predictions: np.ndarray
    action_probabilities: np.ndarray
    recurrent_h: np.ndarray
    recurrent_c: np.ndarray

    def validate(self) -> None:
        length = len(self.actions)
        if length == 0:
            raise ValueError("policy episode cannot be empty")
        for array in (
            self.frame_blocks, self.position_states, self.rewards,
            self.old_log_probabilities, self.old_values, self.advantages,
            self.returns, self.auxiliary_targets,
            self.auxiliary_mask,
            self.auxiliary_predictions,
            self.action_probabilities,
            self.recurrent_h, self.recurrent_c,
        ):
            if len(array) != length:
                raise ValueError("policy episode arrays must have equal length")
            if not np.all(np.isfinite(array)):
                raise ValueError("policy episode contains non-finite values")


def _decision_indices(length: int, interval: int) -> list[int]:
    if length <= interval - 1:
        return []
    indices: list[int] = []
    index = interval - 1
    while True:
        indices.append(index)
        following = min(index + interval, length - 1)
        if following == length - 1:
            return indices
        index = following


def auxiliary_targets(
    trajectory: Trajectory,
    environment: EnvironmentConfig,
    horizons: tuple[int, ...],
) -> np.ndarray:
    """Future outcomes are training targets only; never policy inputs."""
    return auxiliary_targets_with_mask(trajectory, environment, horizons)[0]


def auxiliary_targets_with_mask(
    trajectory: Trajectory,
    environment: EnvironmentConfig,
    horizons: tuple[int, ...],
) -> tuple[np.ndarray, np.ndarray]:
    """Return future outcomes and mask horizons not fully observed before retirement."""
    indices = _decision_indices(len(trajectory.timestamps_ms), environment.decision_interval_seconds)
    result = np.zeros((len(indices), len(horizons) * 3), dtype=np.float32)
    mask = np.zeros_like(result)
    prices = trajectory.mark_prices_usd
    for row, index in enumerate(indices):
        base = max(float(prices[index]), 1e-18)
        values: list[float] = []
        for column, horizon in enumerate(horizons):
            end = index + horizon * environment.decision_interval_seconds
            if end >= len(prices):
                values.extend((0.0, 0.0, 0.0))
                continue
            future = np.maximum(prices[index : end + 1], 1e-18)
            values.extend((
                math.log(float(future[-1]) / base),
                math.log(float(np.max(future)) / base),
                math.log(float(np.min(future)) / base),
            ))
            mask[row, column * 3 : column * 3 + 3] = 1.0
        result[row] = np.asarray(values, dtype=np.float32)
    return result, mask


@torch.no_grad()
def rollout(
    trajectory: Trajectory,
    model: RecurrentActorCritic,
    scaler: FeatureScaler,
    environment_config: EnvironmentConfig,
    ppo_config: PPOConfig,
    device: torch.device,
    *,
    deterministic: bool,
) -> PolicyEpisode:
    environment = ReplayEnvironment(trajectory, environment_config)
    observation = environment.reset()
    if observation is None:
        raise ValueError("trajectory is shorter than one decision interval")
    model.eval()
    hidden = None
    blocks: list[np.ndarray] = []
    positions: list[np.ndarray] = []
    actions: list[int] = []
    rewards: list[float] = []
    log_probabilities: list[float] = []
    values: list[float] = []
    auxiliary_predictions: list[np.ndarray] = []
    action_probabilities: list[np.ndarray] = []
    recurrent_h: list[np.ndarray] = []
    recurrent_c: list[np.ndarray] = []
    while observation is not None:
        scaled = scaler.transform(observation.frame_block)
        frame = torch.as_tensor(scaled, dtype=torch.float32, device=device)
        position = torch.as_tensor(observation.position_state, dtype=torch.float32, device=device)
        if hidden is None:
            recurrent_h.append(np.zeros(model.recurrent.hidden_size, dtype=np.float32))
            recurrent_c.append(np.zeros(model.recurrent.hidden_size, dtype=np.float32))
        else:
            recurrent_h.append(hidden[0][:, 0, :].squeeze(0).detach().cpu().numpy().copy())
            recurrent_c.append(hidden[1][:, 0, :].squeeze(0).detach().cpu().numpy().copy())
        action, log_probability, value, probabilities, prediction, hidden = model.act(
            frame, position, hidden, deterministic=deterministic
        )
        blocks.append(observation.frame_block.copy())
        positions.append(observation.position_state.copy())
        result = environment.step(action)
        actions.append(action)
        rewards.append(result.reward)
        log_probabilities.append(log_probability)
        values.append(value)
        auxiliary_predictions.append(prediction.numpy().copy())
        action_probabilities.append(probabilities.numpy().copy())
        observation = result.observation

    reward_array = np.asarray(rewards, dtype=np.float32)
    value_array = np.asarray(values, dtype=np.float32)
    advantage = np.zeros_like(reward_array)
    running = 0.0
    next_value = 0.0
    for index in range(len(reward_array) - 1, -1, -1):
        delta = reward_array[index] + ppo_config.gamma * next_value - value_array[index]
        running = delta + ppo_config.gamma * ppo_config.gae_lambda * running
        advantage[index] = running
        next_value = float(value_array[index])
    targets, target_mask = auxiliary_targets_with_mask(
        trajectory, environment_config, ppo_config.auxiliary_horizons_decisions
    )
    episode = PolicyEpisode(
        campaign_id=trajectory.campaign_id,
        frame_blocks=np.stack(blocks).astype(np.float32),
        position_states=np.stack(positions).astype(np.float32),
        actions=np.asarray(actions, dtype=np.int64),
        rewards=reward_array,
        old_log_probabilities=np.asarray(log_probabilities, dtype=np.float32),
        old_values=value_array,
        advantages=advantage,
        returns=advantage + value_array,
        auxiliary_targets=targets,
        auxiliary_mask=target_mask,
        auxiliary_predictions=np.stack(auxiliary_predictions).astype(np.float32),
        action_probabilities=np.stack(action_probabilities).astype(np.float32),
        recurrent_h=np.stack(recurrent_h).astype(np.float32),
        recurrent_c=np.stack(recurrent_c).astype(np.float32),
    )
    episode.validate()
    return episode


class PPOTrainer:
    def __init__(
        self,
        feature_count: int,
        scaler: FeatureScaler,
        output_root: Path,
        *,
        ppo_config: PPOConfig | None = None,
        environment_config: EnvironmentConfig | None = None,
        device: str = "auto",
    ) -> None:
        self.config = ppo_config or PPOConfig()
        self.config.validate()
        self.environment = environment_config or EnvironmentConfig()
        self.environment.validate()
        self.scaler = scaler
        self.output_root = Path(output_root)
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.device = choose_device(device)
        self.rng = random.Random(self.config.random_seed)
        np.random.seed(self.config.random_seed)
        torch.manual_seed(self.config.random_seed)
        self.model = RecurrentActorCritic(
            feature_count,
            len(POSITION_FEATURE_NAMES),
            len(self.environment.exposure_levels),
            self.config,
        ).to(self.device)
        self.optimizer = torch.optim.AdamW(
            self.model.parameters(), lr=self.config.learning_rate, weight_decay=0.0
        )
        self.iteration = 0

    def load_market_representation(self, checkpoint_path: Path) -> dict:
        """Transfer only causal encoder/recurrent/forecaster weights."""
        checkpoint = torch.load(checkpoint_path, map_location=self.device, weights_only=False)
        source = checkpoint["model"]
        current = self.model.state_dict()
        prefixes = ("feature_encoder.", "recurrent.", "auxiliary.")
        transferred = []
        for name, value in source.items():
            if not name.startswith(prefixes):
                continue
            if name not in current or current[name].shape != value.shape:
                raise ValueError(f"incompatible representation tensor: {name}")
            current[name] = value
            transferred.append(name)
        if not transferred:
            raise ValueError("checkpoint contained no compatible representation weights")
        self.model.load_state_dict(current)
        return {
            "source": str(Path(checkpoint_path).resolve()),
            "source_iteration": int(checkpoint.get("iteration", -1)),
            "transferred_tensors": transferred,
        }

    def collect(self, trajectories: Iterable[Trajectory]) -> list[PolicyEpisode]:
        return [
            rollout(
                trajectory, self.model, self.scaler, self.environment,
                self.config, self.device, deterministic=False,
            )
            for trajectory in trajectories
        ]

    def update(self, episodes: list[PolicyEpisode]) -> dict[str, float]:
        if not episodes:
            raise ValueError("PPO update requires at least one episode")
        advantages = np.concatenate([episode.advantages for episode in episodes])
        advantage_mean = float(advantages.mean())
        advantage_scale = float(advantages.std())
        advantage_scale = max(advantage_scale, 1e-6)
        for episode in episodes:
            episode.advantages = (
                (episode.advantages - advantage_mean) / advantage_scale
            ).astype(np.float32)

        chunks: list[tuple[PolicyEpisode, int, int, int]] = []
        for episode in episodes:
            for start in range(0, len(episode.actions), self.config.chunk_decisions):
                end = min(len(episode.actions), start + self.config.chunk_decisions)
                context = max(0, start - self.config.burn_in_decisions)
                chunks.append((episode, context, start, end))

        totals = {
            "policy_loss": 0.0,
            "value_loss": 0.0,
            "auxiliary_loss": 0.0,
            "entropy": 0.0,
            "approximate_kl": 0.0,
            "gradient_norm": 0.0,
            "updates": 0.0,
        }
        self.model.train()
        for _epoch in range(self.config.update_epochs):
            self.rng.shuffle(chunks)
            for offset in range(0, len(chunks), self.config.minibatch_chunks):
                metrics = self._update_minibatch(chunks[offset : offset + self.config.minibatch_chunks])
                for key in totals:
                    totals[key] += metrics[key]
        updates = max(totals["updates"], 1.0)
        for key in totals:
            if key != "updates":
                totals[key] /= updates
        self.iteration += 1
        totals["iteration"] = float(self.iteration)
        totals["mean_rollout_log_return"] = float(np.mean([
            episode.rewards.sum() for episode in episodes
        ]))
        totals["mean_rollout_return_pct"] = float(np.mean([
            np.expm1(float(episode.rewards.sum())) * 100.0 for episode in episodes
        ]))
        return totals

    def _update_minibatch(
        self,
        items: list[tuple[PolicyEpisode, int, int, int]],
    ) -> dict[str, float]:
        batch = len(items)
        decisions = max(end - context for _, context, _start, end in items)
        seconds = items[0][0].frame_blocks.shape[1]
        features = items[0][0].frame_blocks.shape[2]
        positions = items[0][0].position_states.shape[1]
        auxiliaries = items[0][0].auxiliary_targets.shape[1]
        frames = np.zeros((batch, decisions, seconds, features), dtype=np.float32)
        position = np.zeros((batch, decisions, positions), dtype=np.float32)
        actions = np.zeros((batch, decisions), dtype=np.int64)
        old_log = np.zeros((batch, decisions), dtype=np.float32)
        returns = np.zeros((batch, decisions), dtype=np.float32)
        advantages = np.zeros((batch, decisions), dtype=np.float32)
        auxiliary = np.zeros((batch, decisions, auxiliaries), dtype=np.float32)
        auxiliary_mask = np.zeros((batch, decisions, auxiliaries), dtype=np.float32)
        mask = np.zeros((batch, decisions), dtype=np.float32)
        initial_h = np.zeros((1, batch, self.config.recurrent_hidden), dtype=np.float32)
        initial_c = np.zeros((1, batch, self.config.recurrent_hidden), dtype=np.float32)
        for row, (episode, context, start, end) in enumerate(items):
            length = end - context
            learning = start - context
            frames[row, :length] = episode.frame_blocks[context:end]
            position[row, :length] = episode.position_states[context:end]
            actions[row, :length] = episode.actions[context:end]
            old_log[row, :length] = episode.old_log_probabilities[context:end]
            returns[row, :length] = episode.returns[context:end]
            advantages[row, :length] = episode.advantages[context:end]
            auxiliary[row, :length] = episode.auxiliary_targets[context:end]
            auxiliary_mask[row, :length] = episode.auxiliary_mask[context:end]
            mask[row, learning:length] = 1.0
            initial_h[0, row] = episode.recurrent_h[context]
            initial_c[0, row] = episode.recurrent_c[context]
        frames = self.scaler.transform(frames)
        tensor = lambda value, dtype: torch.as_tensor(value, dtype=dtype, device=self.device)
        frame_tensor = tensor(frames, torch.float32)
        position_tensor = tensor(position, torch.float32)
        action_tensor = tensor(actions, torch.long)
        old_log_tensor = tensor(old_log, torch.float32)
        return_tensor = tensor(returns, torch.float32)
        advantage_tensor = tensor(advantages, torch.float32)
        auxiliary_tensor = tensor(auxiliary, torch.float32)
        auxiliary_mask_tensor = tensor(auxiliary_mask, torch.float32)
        mask_tensor = tensor(mask, torch.float32)
        denominator = mask_tensor.sum().clamp_min(1.0)

        hidden = (
            tensor(initial_h, torch.float32),
            tensor(initial_c, torch.float32),
        )
        logits, values, auxiliary_predictions, _ = self.model(
            frame_tensor, position_tensor, hidden
        )
        log_probabilities = torch.log_softmax(logits, dim=-1)
        selected = log_probabilities.gather(2, action_tensor[..., None]).squeeze(-1)
        ratio = torch.exp(selected - old_log_tensor)
        unclipped = ratio * advantage_tensor
        clipped = torch.clamp(
            ratio, 1.0 - self.config.clip_ratio, 1.0 + self.config.clip_ratio
        ) * advantage_tensor
        policy_loss = -(torch.minimum(unclipped, clipped) * mask_tensor).sum() / denominator
        value_loss = (((values - return_tensor) ** 2) * mask_tensor).sum() / denominator
        auxiliary_by_target = functional.smooth_l1_loss(
            auxiliary_predictions, auxiliary_tensor, reduction="none"
        )
        supervised_mask = auxiliary_mask_tensor * mask_tensor[..., None]
        auxiliary_loss = (
            auxiliary_by_target * supervised_mask
        ).sum() / supervised_mask.sum().clamp_min(1.0)
        probabilities = torch.softmax(logits, dim=-1)
        entropy_by_step = -(probabilities * log_probabilities).sum(dim=-1)
        entropy = (entropy_by_step * mask_tensor).sum() / denominator
        loss = (
            policy_loss
            + self.config.value_coefficient * value_loss
            + self.config.auxiliary_coefficient * auxiliary_loss
            - self.config.entropy_coefficient * entropy
        )
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        gradient_norm = torch.nn.utils.clip_grad_norm_(
            self.model.parameters(), self.config.maximum_gradient_norm
        )
        self.optimizer.step()
        approximate_kl = (
            ((old_log_tensor - selected) * mask_tensor).sum() / denominator
        ).abs()
        return {
            "policy_loss": float(policy_loss.item()),
            "value_loss": float(value_loss.item()),
            "auxiliary_loss": float(auxiliary_loss.item()),
            "entropy": float(entropy.item()),
            "approximate_kl": float(approximate_kl.item()),
            "gradient_norm": float(gradient_norm),
            "updates": 1.0,
        }

    def save(self, path: Path, metrics: dict | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        torch.save({
            "model": self.model.state_dict(),
            "optimizer": self.optimizer.state_dict(),
            "iteration": self.iteration,
            "ppo_config": asdict(self.config),
            "environment_config": asdict(self.environment),
            "architecture": self.model.architecture(),
            "metrics": metrics or {},
            "saved_at_unix": time.time(),
        }, temporary)
        shutil.move(temporary, path)
        path.with_suffix(path.suffix + ".json").write_text(json.dumps({
            "iteration": self.iteration,
            "ppo_config": asdict(self.config),
            "environment_config": asdict(self.environment),
            "architecture": self.model.architecture(),
            "metrics": metrics or {},
        }, indent=2, sort_keys=True) + "\n")
        return path


def load_model(
    checkpoint_path: Path,
    device: torch.device,
) -> tuple[RecurrentActorCritic, PPOConfig, EnvironmentConfig, dict]:
    checkpoint = torch.load(checkpoint_path, map_location=device, weights_only=False)
    ppo_values = dict(checkpoint["ppo_config"])
    ppo_values.setdefault("policy_uses_auxiliary_forecasts", False)
    ppo_values.setdefault("policy_detaches_market_state", False)
    ppo_values["auxiliary_horizons_decisions"] = tuple(
        ppo_values["auxiliary_horizons_decisions"]
    )
    environment_values = dict(checkpoint["environment_config"])
    environment_values["exposure_levels"] = tuple(environment_values["exposure_levels"])
    ppo_config = PPOConfig(**ppo_values)
    environment = EnvironmentConfig(**environment_values)
    architecture = checkpoint["architecture"]
    model = RecurrentActorCritic(
        architecture["feature_count"], architecture["position_count"],
        architecture["action_count"], ppo_config,
    ).to(device)
    model.load_state_dict(checkpoint["model"])
    model.eval()
    return model, ppo_config, environment, checkpoint
