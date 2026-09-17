from __future__ import annotations

from dataclasses import dataclass
from math import log
from typing import Any

import numpy as np

from .config import EnvironmentConfig, OBSERVED_EXECUTION, OBSERVED_SCHEMA
from .contracts import Trajectory
from .execution import (
    constant_product_buy_with_quote,
    liquidatable_sell_tokens,
)


POSITION_FEATURE_NAMES = (
    "target_exposure",
    "actual_exposure",
    "cash_fraction",
    "token_value_fraction",
    "log_equity_relative_to_start",
    "log_seconds_since_exposure_change",
    "last_action_unfilled",
)


@dataclass(frozen=True)
class DecisionObservation:
    frame_block: np.ndarray
    position_state: np.ndarray
    timestamp_ms: int


@dataclass(frozen=True)
class StepResult:
    observation: DecisionObservation | None
    reward: float
    done: bool
    info: dict[str, Any]


class ReplayEnvironment:
    """Deterministic, long-only, isolated-$500 replay for one coin campaign."""

    def __new__(cls, trajectory, config=None, **kwargs):
        if cls is ReplayEnvironment and config is not None and config.execution_model == OBSERVED_EXECUTION:
            from .observed_environment import ObservedPriceEnvironment
            return object.__new__(ObservedPriceEnvironment)
        return object.__new__(cls)

    def __init__(self, trajectory: Trajectory, config: EnvironmentConfig | None = None,
                 *, track_equity_path: bool = False) -> None:
        self.trajectory = trajectory
        self.config = config or EnvironmentConfig()
        self.config.validate()
        self.trajectory.validate()
        if self.trajectory.virtual_quote_reserves_usd is None:
            raise ValueError("replay requires verified explicit virtual reserves; obsolete corpus is not executable")
        self._interval = self.config.decision_interval_seconds
        self.track_equity_path = track_equity_path
        self.reset()

    @property
    def feature_count(self) -> int:
        return self.trajectory.features.shape[1]

    @property
    def action_count(self) -> int:
        return len(self.config.exposure_levels)

    def reset(self) -> DecisionObservation | None:
        self.cash = self.config.starting_equity_usd
        self.tokens = 0.0
        self.target_exposure = 0.0
        self.last_change_index = 0
        self.last_action_unfilled = False
        self.bankrupt = False
        self.forced_liquidation_failed = False
        self._curve_index = 0
        self._curve_tokens = float(self.trajectory.token_reserves[0])
        self._curve_quote = float(self.trajectory.quote_reserves_usd[0])
        self._decision_index = self._interval - 1
        self._terminal = len(self.trajectory.timestamps_ms) <= self._decision_index
        return None if self._terminal else self._observation()

    def _reserves(self, index: int) -> tuple[float, float]:
        """Apply observed reserve changes while retaining our simulated fills.

        This is an explicit exogenous-reserve-delta approximation, not a full
        counterfactual Solana execution. Unchanged market frames cannot refill
        money we just withdrew. An observed complete drain also drains our
        contribution, rather than resurrecting liquidity from an old buy.
        """
        if index < self._curve_index:
            raise ValueError("counterfactual reserve state cannot move backward")
        for second in range(self._curve_index + 1, index + 1):
            old_tokens = float(self.trajectory.token_reserves[second - 1])
            old_quote = float(self.trajectory.quote_reserves_usd[second - 1])
            tokens = float(self.trajectory.token_reserves[second])
            quote = float(self.trajectory.quote_reserves_usd[second])
            self._curve_tokens = max(0.0, self._curve_tokens + tokens - old_tokens) if tokens > 0 else 0.0
            self._curve_quote = max(0.0, self._curve_quote + quote - old_quote) if quote > 0 else 0.0
        self._curve_index = index
        return self._curve_tokens, self._curve_quote

    def _mark_equity(self, index: int) -> float:
        liquidation = liquidatable_sell_tokens(
            self.tokens,
            *self._reserves(index),
            fee_fraction=self.config.pool_fee_fraction,
            virtual_quote_reserve_usd=float(self.trajectory.virtual_quote_reserves_usd[index]),
        )
        liquidation_value = liquidation.output_amount if liquidation else 0.0
        return max(0.0, self.cash + liquidation_value)

    def _position_state(self, index: int) -> np.ndarray:
        equity = self._mark_equity(index)
        token_value = max(0.0, equity - self.cash)
        denominator = max(equity, self.config.bankruptcy_equity_floor_usd)
        return np.asarray(
            [
                self.target_exposure,
                token_value / denominator,
                self.cash / denominator,
                token_value / denominator,
                log(denominator / self.config.starting_equity_usd),
                np.log1p(max(0, index - self.last_change_index)),
                float(self.last_action_unfilled),
            ],
            dtype=np.float32,
        )

    def _observation(self) -> DecisionObservation:
        start = self._decision_index - self._interval + 1
        block = self.trajectory.features[start : self._decision_index + 1]
        if block.shape[0] != self._interval:
            raise RuntimeError("decision block is not complete")
        return DecisionObservation(
            frame_block=block,
            position_state=self._position_state(self._decision_index),
            timestamp_ms=int(self.trajectory.timestamps_ms[self._decision_index]),
        )

    def step(self, action: int) -> StepResult:
        if self._terminal:
            raise RuntimeError("episode is already complete")
        if not 0 <= action < self.action_count:
            raise ValueError("action is outside the exposure space")
        index = self._decision_index
        wealth_before = max(self._mark_equity(index), self.config.bankruptcy_equity_floor_usd)
        requested = self.config.exposure_levels[action]
        filled, traded_usd = self._rebalance(index, requested)
        self.last_action_unfilled = not filled
        if filled and requested != self.target_exposure:
            self.target_exposure = requested
        if traded_usd > 0:
            self.last_change_index = index

        next_index = min(index + self._interval, len(self.trajectory.timestamps_ms) - 1)
        equity_path = ([self._mark_equity(second) for second in range(index, next_index + 1)]
                       if self.track_equity_path else None)
        done = next_index == len(self.trajectory.timestamps_ms) - 1
        liquidation: dict[str, Any] = {}
        if done and self.tokens > 0:
            liquidation = self._force_liquidate(next_index)
        wealth_after = max(self._mark_equity(next_index), self.config.bankruptcy_equity_floor_usd)
        if equity_path is not None:
            equity_path[-1] = self._mark_equity(next_index)
        self.bankrupt = wealth_after <= self.config.bankruptcy_equity_floor_usd
        reward = log(wealth_after / wealth_before)
        self._decision_index = next_index
        self._terminal = done
        observation = None if done else self._observation()
        return StepResult(
            observation=observation,
            reward=reward,
            done=done,
            info={
                "campaign_id": self.trajectory.campaign_id,
                "timestamp_ms": int(self.trajectory.timestamps_ms[index]),
                "requested_exposure": requested,
                "filled": filled,
                "traded_usd": traded_usd,
                "equity_before": wealth_before,
                "equity_after": wealth_after,
                "bankrupt": self.bankrupt,
                **({"equity_path": equity_path} if equity_path is not None else {}),
                **liquidation,
            },
        )

    def _rebalance(self, index: int, requested: float) -> tuple[bool, float]:
        equity = self._mark_equity(index)
        if equity <= self.config.bankruptcy_equity_floor_usd:
            return False, 0.0
        tokens_in_pool, real_quote = self._reserves(index)
        virtual = float(self.trajectory.virtual_quote_reserves_usd[index])
        mark = (real_quote + virtual) / tokens_in_pool if tokens_in_pool > 0 and real_quote > 0 else 0.0
        if mark <= 0:
            return False, 0.0
        # Exposure is a fraction of liquidatable wealth, not mid-price token
        # notional. Dividing liquidation equity by mid-price caused repeated
        # identical targets to sell/rebuy solely because of price impact.
        delta_usd = requested * equity - (equity - self.cash)
        if abs(delta_usd) <= 1e-10 * max(1.0, equity):
            return True, 0.0
        fee = self.config.network_fee_usd_per_swap
        if delta_usd > 0:
            reserves = (tokens_in_pool, real_quote)
            available = max(0.0, self.cash - fee)
            quote = constant_product_buy_with_quote(
                min(delta_usd, available), *reserves, fee_fraction=self.config.pool_fee_fraction,
                virtual_quote_reserve_usd=virtual,
            )
            if quote is None or quote.output_amount <= 0:
                return False, 0.0
            cost = quote.input_amount
            self.cash -= cost + fee
            self.tokens += quote.output_amount
            self._curve_tokens -= quote.output_amount
            self._curve_quote += cost / (1.0 + self.config.pool_fee_fraction)
            return True, cost
        wanted_raw_quote = (-delta_usd + fee) / (1.0 - self.config.pool_fee_fraction)
        effective_quote = real_quote + virtual
        sold = (self.tokens if requested == 0 or wanted_raw_quote >= effective_quote else
                min(self.tokens, tokens_in_pool * wanted_raw_quote / (effective_quote - wanted_raw_quote)))
        quote = liquidatable_sell_tokens(
            sold, tokens_in_pool, real_quote,
            fee_fraction=self.config.pool_fee_fraction,
            virtual_quote_reserve_usd=virtual,
        )
        if quote is None:
            return False, 0.0
        proceeds = quote.output_amount
        if self.cash + proceeds < fee:
            return False, 0.0
        self.tokens -= quote.input_amount
        self.cash += proceeds - fee
        self._curve_tokens += quote.input_amount
        self._curve_quote = max(0.0, self._curve_quote - proceeds / (1.0 - self.config.pool_fee_fraction))
        return quote.input_amount >= sold * (1 - 1e-12), proceeds

    def _force_liquidate(self, index: int) -> dict[str, Any]:
        requested_tokens = self.tokens
        quote = liquidatable_sell_tokens(
            self.tokens, *self._reserves(index),
            fee_fraction=self.config.pool_fee_fraction,
            virtual_quote_reserve_usd=float(self.trajectory.virtual_quote_reserves_usd[index]),
        )
        if quote is None:
            self.forced_liquidation_failed = True
            self.tokens = 0.0
            self.target_exposure = 0.0
            return {"forced_liquidation": True, "forced_liquidation_failed": True,
                    "liquidated_tokens": 0.0, "written_off_tokens": requested_tokens}
        proceeds = quote.output_amount
        self.cash += max(0.0, proceeds - self.config.network_fee_usd_per_swap)
        self._curve_tokens += quote.input_amount
        self._curve_quote = max(0.0, self._curve_quote - proceeds / (1.0 - self.config.pool_fee_fraction))
        residual = max(0.0, requested_tokens - quote.input_amount)
        self.forced_liquidation_failed = residual > requested_tokens * 1e-12
        self.tokens = 0.0
        self.target_exposure = 0.0
        return {"forced_liquidation": True, "forced_liquidation_failed": self.forced_liquidation_failed,
                "liquidated_tokens": quote.input_amount, "written_off_tokens": residual}


def available_decisions(trajectory: Trajectory, decision_interval_seconds: int = 30) -> int:
    if len(trajectory.timestamps_ms) <= decision_interval_seconds - 1:
        return 0
    remaining = len(trajectory.timestamps_ms) - decision_interval_seconds
    return remaining // decision_interval_seconds + 1
