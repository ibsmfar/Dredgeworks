#!/usr/bin/env python3
"""Pure causal multi-horizon target construction for trajectory research.

The caller supplies a price known at observation time and future five-second
buckets.  This module never reads feature rows and never exposes future values
as inputs.  It intentionally refuses incomplete or gapped future coverage.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable

from model_contract import (
    BARRIER_PAIRS,
    HORIZONS_SECONDS,
    MAE_THRESHOLDS,
    MFE_THRESHOLDS,
    OBSERVATION_GRID_SECONDS,
    TERMINAL_RETURN_THRESHOLDS,
    BarrierPair,
)


class InsufficientFutureCoverage(ValueError):
    """Raised when a requested label horizon is not continuously observed."""


@dataclass(frozen=True)
class PriceBucket:
    """A completed causal bucket identified by its ending epoch."""

    end_epoch: int
    high: float
    low: float
    close: float

    def validate(self) -> None:
        if self.end_epoch <= 0:
            raise ValueError("bucket end_epoch must be positive")
        if min(self.high, self.low, self.close) <= 0:
            raise ValueError("bucket prices must be positive")
        if self.high < max(self.low, self.close):
            raise ValueError("bucket high is inconsistent")
        if self.low > min(self.high, self.close):
            raise ValueError("bucket low is inconsistent")


@dataclass(frozen=True)
class BarrierOutcome:
    pair: str
    outcome: str
    first_hit_epoch: int | None


@dataclass(frozen=True)
class HorizonTargets:
    horizon_seconds: int
    terminal_return: float
    mfe: float
    mae: float
    terminal_above: dict[str, int]
    terminal_below: dict[str, int]
    mfe_events: dict[str, int]
    mae_events: dict[str, int]
    barriers: tuple[BarrierOutcome, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def threshold_key(value: float) -> str:
    sign = "p" if value >= 0 else "m"
    magnitude = int(round(abs(value) * 100))
    return f"{sign}{magnitude}"


def validate_future_buckets(
    observation_epoch: int,
    horizon_seconds: int,
    buckets: list[PriceBucket],
    grid_seconds: int,
) -> list[PriceBucket]:
    if horizon_seconds <= 0 or horizon_seconds % grid_seconds:
        raise ValueError("horizon must be a positive multiple of the grid")
    endpoint = observation_epoch + horizon_seconds
    selected = [item for item in buckets if observation_epoch < item.end_epoch <= endpoint]
    expected_epochs = list(range(observation_epoch + grid_seconds, endpoint + 1, grid_seconds))
    actual_epochs = [item.end_epoch for item in selected]
    if actual_epochs != expected_epochs:
        raise InsufficientFutureCoverage(
            f"future coverage mismatch for {horizon_seconds}s: "
            f"expected {len(expected_epochs)} ordered buckets, received {len(actual_epochs)}"
        )
    for item in selected:
        item.validate()
    return selected


def barrier_outcome(
    observation_price: float,
    buckets: Iterable[PriceBucket],
    pair: BarrierPair,
) -> BarrierOutcome:
    """Return first barrier hit; same-bucket dual hits remain ambiguous.

    OHLC buckets do not reveal intrabucket ordering.  Guessing the order would
    create false precision and potentially optimistic labels.
    """

    for bucket in buckets:
        up = bucket.high / observation_price - 1.0 >= pair.upside
        down = bucket.low / observation_price - 1.0 <= pair.downside
        if up and down:
            return BarrierOutcome(pair.name, "ambiguous_same_bucket", bucket.end_epoch)
        if up:
            return BarrierOutcome(pair.name, "up_first", bucket.end_epoch)
        if down:
            return BarrierOutcome(pair.name, "down_first", bucket.end_epoch)
    return BarrierOutcome(pair.name, "neither", None)


def build_horizon_targets(
    observation_epoch: int,
    observation_price: float,
    future_buckets: Iterable[PriceBucket],
    horizon_seconds: int,
    *,
    grid_seconds: int = OBSERVATION_GRID_SECONDS,
) -> HorizonTargets:
    if observation_price <= 0:
        raise ValueError("observation_price must be positive")
    buckets = sorted(future_buckets, key=lambda item: item.end_epoch)
    if len({item.end_epoch for item in buckets}) != len(buckets):
        raise ValueError("future buckets contain duplicate epochs")
    selected = validate_future_buckets(
        observation_epoch, horizon_seconds, buckets, grid_seconds
    )
    terminal_return = selected[-1].close / observation_price - 1.0
    mfe = max(item.high for item in selected) / observation_price - 1.0
    mae = min(item.low for item in selected) / observation_price - 1.0
    positive_terminal = tuple(value for value in TERMINAL_RETURN_THRESHOLDS if value >= 0)
    negative_terminal = tuple(value for value in TERMINAL_RETURN_THRESHOLDS if value < 0)
    return HorizonTargets(
        horizon_seconds=horizon_seconds,
        terminal_return=terminal_return,
        mfe=mfe,
        mae=mae,
        terminal_above={
            threshold_key(value): int(terminal_return >= value)
            for value in positive_terminal
        },
        terminal_below={
            threshold_key(value): int(terminal_return <= value)
            for value in negative_terminal
        },
        mfe_events={
            threshold_key(value): int(mfe >= value) for value in MFE_THRESHOLDS
        },
        mae_events={
            threshold_key(value): int(mae <= value) for value in MAE_THRESHOLDS
        },
        barriers=tuple(
            barrier_outcome(observation_price, selected, pair) for pair in BARRIER_PAIRS
        ),
    )


def build_multi_horizon_targets(
    observation_epoch: int,
    observation_price: float,
    future_buckets: Iterable[PriceBucket],
    *,
    horizons_seconds: tuple[int, ...] = HORIZONS_SECONDS,
    grid_seconds: int = OBSERVATION_GRID_SECONDS,
) -> dict[int, HorizonTargets]:
    buckets = tuple(future_buckets)
    return {
        horizon: build_horizon_targets(
            observation_epoch,
            observation_price,
            buckets,
            horizon,
            grid_seconds=grid_seconds,
        )
        for horizon in horizons_seconds
    }
