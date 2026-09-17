from __future__ import annotations

import hashlib
import os
import random
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .config import EnvironmentConfig
from .contracts import Trajectory
from .environment import ReplayEnvironment
from .replay import ExperienceEpisode


COUNTERFACTUAL_VERSION = "counterfactual-v1"


@dataclass(frozen=True)
class CounterfactualConfig:
    """Small, deliberately diverse action coverage for one observed market path."""

    sticky_ranges: tuple[tuple[str, int, int], ...] = (
        ("sticky-short", 1, 3),
        ("sticky-medium", 4, 10),
        ("sticky-long", 10, 30),
    )

    def validate(self) -> None:
        names: set[str] = set()
        for name, minimum, maximum in self.sticky_ranges:
            if not name or name in names:
                raise ValueError("counterfactual variant names must be unique")
            if minimum <= 0 or maximum < minimum:
                raise ValueError("sticky decision ranges must be positive and ordered")
            names.add(name)


def _stable_seed(campaign_id: str, variant: str) -> int:
    digest = hashlib.sha256(f"{campaign_id}|{COUNTERFACTUAL_VERSION}|{variant}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _episode_id(campaign_id: str, variant: str) -> str:
    return f"{campaign_id}--cf-v1--{variant}"


def rollout_action_policy(
    trajectory: Trajectory,
    environment_config: EnvironmentConfig,
    *,
    variant: str,
    choose_action: Callable[[int, int], int],
) -> ExperienceEpisode:
    """Replay an action policy without granting it access to future market data."""
    environment = ReplayEnvironment(trajectory, environment_config)
    observation = environment.reset()
    if observation is None:
        raise ValueError("trajectory is shorter than one decision interval")
    blocks: list[np.ndarray] = []
    positions: list[np.ndarray] = []
    actions: list[int] = []
    rewards: list[float] = []
    dones: list[bool] = []
    decision = 0
    previous_action = 0
    while observation is not None:
        action = int(choose_action(decision, previous_action))
        if not 0 <= action < environment.action_count:
            raise ValueError("counterfactual action is outside the exposure space")
        blocks.append(observation.frame_block.copy())
        positions.append(observation.position_state.copy())
        result = environment.step(action)
        actions.append(action)
        rewards.append(result.reward)
        dones.append(result.done)
        previous_action = action
        decision += 1
        observation = result.observation
    episode = ExperienceEpisode(
        episode_id=_episode_id(trajectory.campaign_id, variant),
        campaign_id=trajectory.campaign_id,
        policy_version=f"{COUNTERFACTUAL_VERSION}:{variant}",
        frame_blocks=np.stack(blocks),
        position_states=np.stack(positions),
        actions=np.asarray(actions, dtype=np.int64),
        rewards=np.asarray(rewards, dtype=np.float32),
        dones=np.asarray(dones, dtype=np.bool_),
        complete=True,
        variant_kind=variant,
    )
    episode.validate()
    return episode


def generate_counterfactuals(
    trajectory: Trajectory,
    environment_config: EnvironmentConfig,
    config: CounterfactualConfig | None = None,
) -> list[ExperienceEpisode]:
    """Generate balanced action coverage, never a hindsight-selected best path."""
    config = config or CounterfactualConfig()
    config.validate()
    episodes: list[ExperienceEpisode] = []
    for action, exposure in enumerate(environment_config.exposure_levels):
        label = f"fixed-{int(round(exposure * 100)):03d}"
        episodes.append(rollout_action_policy(
            trajectory,
            environment_config,
            variant=label,
            choose_action=lambda _decision, _previous, selected=action: selected,
        ))

    action_count = len(environment_config.exposure_levels)
    for name, minimum, maximum in config.sticky_ranges:
        rng = random.Random(_stable_seed(trajectory.campaign_id, name))
        held_action = 0
        remaining = 0

        def choose(_decision: int, previous: int) -> int:
            nonlocal held_action, remaining
            if remaining <= 0:
                alternatives = [action for action in range(action_count) if action != previous]
                held_action = rng.choice(alternatives) if alternatives else previous
                remaining = rng.randint(minimum, maximum)
            remaining -= 1
            return held_action

        episodes.append(rollout_action_policy(
            trajectory,
            environment_config,
            variant=name,
            choose_action=choose,
        ))
    return episodes


def episode_metrics(
    episode: ExperienceEpisode,
    environment_config: EnvironmentConfig,
) -> dict[str, float | int | str]:
    episode.validate()
    starting = environment_config.starting_equity_usd
    equity = starting * np.exp(np.cumsum(episode.rewards.astype(np.float64)))
    full_path = np.concatenate(([starting], equity))
    running_high = np.maximum.accumulate(full_path)
    levels = np.asarray(environment_config.exposure_levels, dtype=np.float64)
    target_exposures = levels[episode.actions]
    turnover = np.abs(np.diff(np.concatenate(([0.0], target_exposures, [0.0])))).sum()
    return {
        "episode_id": episode.episode_id,
        "variant_kind": episode.variant_kind,
        "decisions": len(episode.actions),
        "final_equity_usd": float(equity[-1]),
        "return_pct": float((equity[-1] / starting - 1.0) * 100.0),
        "maximum_drawdown_pct": float(np.min(full_path / running_high - 1.0) * 100.0),
        "mean_target_exposure_pct": float(target_exposures.mean() * 100.0),
        "target_turnover_multiple": float(turnover),
        "action_changes": int(np.count_nonzero(np.diff(episode.actions))),
    }


def build_forward_evaluation(
    trajectory: Trajectory,
    live_episode: ExperienceEpisode,
    counterfactuals: list[ExperienceEpisode],
    environment_config: EnvironmentConfig,
) -> dict:
    """Describe an unseen greedy path; diagnostics never become reward or input."""
    live = episode_metrics(live_episode, environment_config)
    baselines = {
        episode.variant_kind: episode_metrics(episode, environment_config)
        for episode in counterfactuals
    }
    fixed = [row for name, row in baselines.items() if name.startswith("fixed-")]
    best_fixed = max(fixed, key=lambda row: float(row["return_pct"]))
    decision_start = environment_config.decision_interval_seconds - 1
    base = float(trajectory.mark_prices_usd[decision_start])
    future = trajectory.mark_prices_usd[decision_start:]
    maximum_mark_upside = float((np.max(future) / base - 1.0) * 100.0) if base > 0 else 0.0
    maximum_mark_downside = float((np.min(future) / base - 1.0) * 100.0) if base > 0 else 0.0
    positive_reference = max(0.0, float(best_fixed["return_pct"]))
    capture = None if positive_reference <= 0 else (
        max(0.0, float(live["return_pct"])) / positive_reference
    )
    return {
        "evaluation_version": "forward-greedy-v1",
        "campaign_id": trajectory.campaign_id,
        "mint": trajectory.mint,
        "source": trajectory.source,
        "activated_at_ms": int(trajectory.timestamps_ms[0]),
        "ended_at_ms": int(trajectory.timestamps_ms[-1]),
        "policy_version": live_episode.policy_version,
        "causal_frozen_policy": True,
        "evaluated_before_campaign_admission": True,
        "policy": live,
        "baselines": baselines,
        "best_fixed_exposure": best_fixed,
        "positive_fixed_return_capture_fraction": capture,
        "maximum_mark_upside_pct": maximum_mark_upside,
        "maximum_mark_downside_pct": maximum_mark_downside,
        "diagnostics_are_not_training_rewards": True,
    }


def write_forward_evaluation(root: Path, record: dict) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{record['campaign_id']}.json"
    with tempfile.NamedTemporaryFile(dir=root, suffix=".json", delete=False, mode="w") as handle:
        temporary = Path(handle.name)
        import json
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)
    return target
