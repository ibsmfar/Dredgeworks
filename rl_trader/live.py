from __future__ import annotations

import json
import random
from dataclasses import dataclass
from math import log
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .config import EnvironmentConfig
from .contracts import MarketFrame
from .environment import POSITION_FEATURE_NAMES, DecisionObservation
from .execution import (
    constant_product_buy_for_tokens,
    constant_product_buy_with_quote,
    constant_product_sell_tokens,
)
from .model import RecurrentDistributionalQ
from .replay import ExperienceEpisode, PersistentReplayBuffer
from .scaler import FeatureScaler


@dataclass(frozen=True)
class LiveAction:
    campaign_id: str
    timestamp_ms: int
    action: int
    requested_exposure: float
    filled: bool
    equity_usd: float
    policy_version: str
    selection_mode: str
    epsilon: float


@dataclass(frozen=True)
class PreparedRetirement:
    episode: ExperienceEpisode
    record: dict[str, Any]


class LivePaperSession:
    """Incremental paper session fed by completed causal MarketFrames."""

    def __init__(
        self,
        campaign_id: str,
        model: RecurrentDistributionalQ,
        replay: PersistentReplayBuffer,
        action_log: Path,
        *,
        policy_version: str,
        environment_config: EnvironmentConfig | None = None,
        device: torch.device | None = None,
        scaler: FeatureScaler | None = None,
        epsilon: float = 0.0,
        random_seed: int = 0,
    ) -> None:
        self.campaign_id = campaign_id
        self.model = model
        self.replay = replay
        self.action_log = Path(action_log)
        self.action_log.parent.mkdir(parents=True, exist_ok=True)
        self.policy_version = policy_version
        self.config = environment_config or EnvironmentConfig()
        self.config.validate()
        self.device = device or next(model.parameters()).device
        self.scaler = scaler
        if not 0.0 <= epsilon <= 1.0:
            raise ValueError("epsilon must be in [0,1]")
        self.epsilon = epsilon
        self.rng = random.Random(random_seed)
        self.frames: list[MarketFrame] = []
        self.cash = self.config.starting_equity_usd
        self.tokens = 0.0
        self.target_exposure = 0.0
        self.last_change_frame = 0
        self.last_unfilled = False
        self.hidden = None
        self.blocks: list[np.ndarray] = []
        self.positions: list[np.ndarray] = []
        self.actions: list[int] = []
        self.rewards: list[float] = []
        self.dones: list[bool] = []
        self.pending_equity_before: float | None = None
        self.closed = False

    def ingest(self, frame: MarketFrame) -> LiveAction | None:
        if self.closed:
            raise RuntimeError("live campaign is closed")
        if self.frames and frame.timestamp_ms != self.frames[-1].timestamp_ms + 1_000:
            raise ValueError("live frames must be contiguous one-second buckets")
        if self.frames:
            frame.validate(len(self.frames[0].features))
        else:
            frame.validate()
        self.frames.append(frame)
        interval = self.config.decision_interval_seconds
        if len(self.frames) % interval:
            return None

        if self.actions:
            self.rewards.append(log(
                max(self._equity(frame), self.config.bankruptcy_equity_floor_usd)
                / max(self.pending_equity_before or self.config.starting_equity_usd,
                      self.config.bankruptcy_equity_floor_usd)
            ))
            self.dones.append(False)

        block = np.stack([item.features for item in self.frames[-interval:]]).astype(np.float32)
        model_block = self.scaler.transform(block) if self.scaler else block
        position = self._position_state(frame)
        tensor_block = torch.from_numpy(model_block).to(self.device)[None, None]
        tensor_position = torch.from_numpy(position).to(self.device)[None, None]
        self.model.eval()
        action, self.hidden, _ = self.model.greedy_action(
            tensor_block, tensor_position, self.hidden
        )
        explored = self.rng.random() < self.epsilon
        if explored:
            action = self.rng.randrange(len(self.config.exposure_levels))
        equity_before = self._equity(frame)
        filled = self._rebalance(frame, self.config.exposure_levels[action])
        self.pending_equity_before = max(equity_before, self.config.bankruptcy_equity_floor_usd)
        self.blocks.append(block)
        self.positions.append(position)
        self.actions.append(action)
        record = LiveAction(
            campaign_id=self.campaign_id,
            timestamp_ms=frame.timestamp_ms,
            action=action,
            requested_exposure=self.config.exposure_levels[action],
            filled=filled,
            equity_usd=self._equity(frame),
            policy_version=self.policy_version,
            selection_mode="exploratory" if explored else "greedy",
            epsilon=self.epsilon,
        )
        with self.action_log.open("a") as handle:
            handle.write(json.dumps({"event": "decision", **record.__dict__}, sort_keys=True) + "\n")
        return record

    def prepare_retirement(self) -> PreparedRetirement | None:
        if self.closed:
            return None
        self.closed = True
        if not self.actions:
            return None
        final = self.frames[-1]
        if self.tokens > 0:
            if final.executable_sell:
                quote = constant_product_sell_tokens(
                    self.tokens, final.token_reserve, final.quote_reserve_usd,
                    fee_fraction=self.config.pool_fee_fraction,
                )
                if quote:
                    self.cash += max(0.0, quote.output_amount - self.config.network_fee_usd_per_swap)
            self.tokens = 0.0
        self.rewards.append(log(
            max(self.cash, self.config.bankruptcy_equity_floor_usd)
            / max(self.pending_equity_before or self.config.starting_equity_usd,
                  self.config.bankruptcy_equity_floor_usd)
        ))
        self.dones.append(True)
        episode = self._episode(complete=True)
        episode.validate()
        return PreparedRetirement(episode, {
            "event": "retired",
            "campaign_id": self.campaign_id,
            "timestamp_ms": final.timestamp_ms,
            "final_equity_usd": self.cash,
            "pnl_usd": self.cash - self.config.starting_equity_usd,
            "return_pct": (self.cash / self.config.starting_equity_usd - 1.0) * 100.0,
            "decisions": len(self.actions),
            "policy_version": self.policy_version,
            "selection_mode": "greedy" if self.epsilon == 0 else "epsilon_greedy",
            "epsilon": self.epsilon,
        })

    def commit_retirement(self, prepared: PreparedRetirement) -> ExperienceEpisode:
        if prepared.episode.campaign_id != self.campaign_id:
            raise ValueError("prepared retirement belongs to another campaign")
        self.replay.add(prepared.episode, priority=1.0)
        return prepared.episode

    def publish_retirement(self, prepared: PreparedRetirement) -> None:
        with self.action_log.open("a") as handle:
            handle.write(json.dumps(prepared.record, sort_keys=True) + "\n")

    def retire(self) -> ExperienceEpisode | None:
        """Compatibility wrapper for an already validated standalone session."""
        prepared = self.prepare_retirement()
        if prepared is None:
            return None
        episode = self.commit_retirement(prepared)
        self.publish_retirement(prepared)
        return episode

    def status_snapshot(self) -> dict[str, Any]:
        frame = self.frames[-1] if self.frames else None
        equity = self._equity(frame) if frame is not None else self.cash
        actual_exposure = max(0.0, equity - self.cash) / max(
            equity, self.config.bankruptcy_equity_floor_usd
        )
        return {
            "equity_usd": equity,
            "pnl_usd": equity - self.config.starting_equity_usd,
            "return_pct": (equity / self.config.starting_equity_usd - 1.0) * 100.0,
            "target_exposure_pct": self.target_exposure * 100.0,
            "actual_exposure_pct": actual_exposure * 100.0,
            "decisions": len(self.actions),
            "position_changes": int(np.count_nonzero(np.diff(self.actions))) if self.actions else 0,
            "has_traded": any(
                self.config.exposure_levels[action] > 0 for action in self.actions
            ),
            "last_frame_timestamp_ms": frame.timestamp_ms if frame is not None else None,
            "policy_version": self.policy_version,
            "selection_mode": "greedy" if self.epsilon == 0 else "epsilon_greedy",
            "epsilon": self.epsilon,
        }

    def _equity(self, frame: MarketFrame) -> float:
        liquidation = constant_product_sell_tokens(
            self.tokens, frame.token_reserve, frame.quote_reserve_usd,
            fee_fraction=self.config.pool_fee_fraction,
        ) if frame.executable_sell else None
        token_value = liquidation.output_amount if liquidation else 0.0
        return max(0.0, self.cash + token_value)

    def _position_state(self, frame: MarketFrame) -> np.ndarray:
        equity = max(self._equity(frame), self.config.bankruptcy_equity_floor_usd)
        token_value = max(0.0, equity - self.cash)
        return np.asarray([
            self.target_exposure,
            token_value / equity,
            self.cash / equity,
            token_value / equity,
            log(equity / self.config.starting_equity_usd),
            np.log1p(max(0, len(self.frames) - self.last_change_frame)),
            float(self.last_unfilled),
        ], dtype=np.float32)

    def _rebalance(self, frame: MarketFrame, requested: float) -> bool:
        equity = self._equity(frame)
        desired = requested * equity / frame.mark_price_usd
        delta = desired - self.tokens
        if abs(delta) <= 1e-12:
            self.last_unfilled = False
            return True
        fee = self.config.network_fee_usd_per_swap
        if delta > 0:
            if not frame.executable_buy:
                self.last_unfilled = True
                return False
            quote = constant_product_buy_for_tokens(
                delta, frame.token_reserve, frame.quote_reserve_usd,
                fee_fraction=self.config.pool_fee_fraction,
            )
            available = max(0.0, self.cash - fee)
            if quote is None or quote.input_amount > available:
                quote = constant_product_buy_with_quote(
                    available, frame.token_reserve, frame.quote_reserve_usd,
                    fee_fraction=self.config.pool_fee_fraction,
                )
            if quote is None:
                self.last_unfilled = True
                return False
            self.cash -= quote.input_amount + fee
            self.tokens += quote.output_amount
        else:
            if not frame.executable_sell:
                self.last_unfilled = True
                return False
            sold = min(-delta, self.tokens)
            quote = constant_product_sell_tokens(
                sold, frame.token_reserve, frame.quote_reserve_usd,
                fee_fraction=self.config.pool_fee_fraction,
            )
            if quote is None:
                self.last_unfilled = True
                return False
            self.tokens -= sold
            self.cash += max(0.0, quote.output_amount - fee)
        self.target_exposure = requested
        self.last_change_frame = len(self.frames)
        self.last_unfilled = False
        return True

    def _episode(self, complete: bool) -> ExperienceEpisode:
        decision_count = len(self.rewards)
        return ExperienceEpisode(
            episode_id=f"live-{self.campaign_id}",
            campaign_id=self.campaign_id,
            policy_version=self.policy_version,
            frame_blocks=np.stack(self.blocks[:decision_count]),
            position_states=np.stack(self.positions[:decision_count]),
            actions=np.asarray(self.actions[:decision_count], dtype=np.int64),
            rewards=np.asarray(self.rewards, dtype=np.float32),
            dones=np.asarray(self.dones, dtype=np.bool_),
            complete=complete,
            variant_kind="live-greedy" if self.epsilon == 0 else "live-exploratory",
        )
