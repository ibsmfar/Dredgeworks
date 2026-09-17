from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
from typing import Any

OBSERVED_SCHEMA = "rl_features_v4_observed_swaps"
OBSERVED_CLEAN_SCHEMA = "rl_features_v5_observed_price_quality"
OBSERVED_SCHEMAS = {OBSERVED_SCHEMA, OBSERVED_CLEAN_SCHEMA}
OBSERVED_EXECUTION = "observed-next-swap-fixed-cost-v1"


@dataclass(frozen=True)
class FeatureConfig:
    # v3 separates real liquidity from signed virtual curve reserves.
    schema_version: str = "rl_features_v3_virtual_curve"
    bucket_seconds: int = 1
    rolling_windows_seconds: tuple[int, ...] = (5, 15, 30, 60, 120, 300)
    standardized_trade_usd: float = 500.0

    def validate(self) -> None:
        if self.bucket_seconds != 1:
            raise ValueError("v1 requires one-second causal frames")
        if not self.rolling_windows_seconds:
            raise ValueError("at least one rolling window is required")
        if tuple(sorted(set(self.rolling_windows_seconds))) != self.rolling_windows_seconds:
            raise ValueError("rolling windows must be unique and increasing")


@dataclass(frozen=True)
class EnvironmentConfig:
    execution_model: str = "pumpswap-virtual-exogenous-reserve-deltas-v1"
    starting_equity_usd: float = 500.0
    decision_interval_seconds: int = 30
    exposure_levels: tuple[float, ...] = (0.0, 0.25, 0.50, 0.75, 1.0)
    network_fee_usd_per_swap: float = 0.0
    pool_fee_fraction: float = 0.0
    bankruptcy_equity_floor_usd: float = 0.01
    slippage_fraction: float = 0.0
    max_trade_to_quote_reserve: float = 0.05

    def validate(self) -> None:
        if self.execution_model not in {"pumpswap-virtual-exogenous-reserve-deltas-v1", OBSERVED_EXECUTION}:
            raise ValueError("incompatible replay execution model")
        if not 0 <= self.slippage_fraction < 1:
            raise ValueError("slippage must be finite and in [0,1)")
        if not 0 < self.max_trade_to_quote_reserve <= 1:
            raise ValueError("trade liquidity fraction must be finite and in (0,1]")
        if not isfinite(self.starting_equity_usd) or self.starting_equity_usd <= 0:
            raise ValueError("starting equity must be positive")
        if self.decision_interval_seconds <= 0:
            raise ValueError("decision interval must be positive")
        if not self.exposure_levels or self.exposure_levels[0] != 0.0:
            raise ValueError("exposure levels must begin flat")
        if any(level < 0 or level > 1 for level in self.exposure_levels):
            raise ValueError("v1 exposure must be long-only between zero and one")
        if tuple(sorted(set(self.exposure_levels))) != self.exposure_levels:
            raise ValueError("exposure levels must be unique and increasing")
        if not 0 <= self.pool_fee_fraction < 1:
            raise ValueError("pool fee fraction must be in [0,1)")
        if not isfinite(self.network_fee_usd_per_swap) or self.network_fee_usd_per_swap < 0:
            raise ValueError("network fee must be finite and non-negative")
        if not 0 < self.bankruptcy_equity_floor_usd <= self.starting_equity_usd:
            raise ValueError("bankruptcy floor must be positive and no larger than starting equity")


@dataclass(frozen=True)
class AgentConfig:
    feature_hidden: int = 128
    recurrent_hidden: int = 256
    position_hidden: int = 32
    quantiles: int = 51
    learning_rate: float = 1e-4
    batch_size: int = 32
    burn_in_steps: int = 4
    unroll_steps: int = 20
    n_step: int = 10
    discount: float = 1.0
    gradient_clip: float = 10.0
    target_update_steps: int = 2_000
    checkpoint_steps: int = 100
    replay_capacity_episodes: int = 20_000
    priority_alpha: float = 0.6
    importance_beta: float = 0.4
    random_seed: int = 7

    def validate(self) -> None:
        for name in ("feature_hidden", "recurrent_hidden", "position_hidden", "quantiles"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        for name in ("batch_size", "unroll_steps", "n_step"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.burn_in_steps < 0:
            raise ValueError("burn_in_steps must be non-negative")
        if not 0 < self.discount <= 1:
            raise ValueError("discount must be in (0, 1]")


def config_dict(*configs: object) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for config in configs:
        result[type(config).__name__] = asdict(config)
    return result


DEFAULT_DATA_ROOT = Path("data/rl_trader")
