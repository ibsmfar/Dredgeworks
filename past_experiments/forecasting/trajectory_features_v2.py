#!/usr/bin/env python3
"""Auditable causal reference feature engine for trajectory_v2.

This implementation prioritizes exact formulas and historical/live parity over
throughput.  A later streaming materializer must match these results before it
is allowed to replace this reference implementation.
"""

from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "tools/acquisition"))

import math
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping

from bundle_state import BundleStateSnapshot


FEATURE_ENGINE_VERSION = "trajectory_features_v2_reference"
FLOW_WINDOWS = (5, 15, 30, 60, 300)
PRICE_WINDOWS = (5, 15, 30, 60, 120, 300)
REGIME_FEATURE_NAMES = (
    "graduate_aggregate_buy_quote_300s",
    "graduate_aggregate_buy_quote_3600s",
    "active_graduate_count_300s",
    "active_graduate_count_3600s",
    "top5_activity_concentration_300s",
    "top5_activity_concentration_3600s",
    "cross_section_positive_share_300s",
    "cross_section_return_p50_300s",
    "cross_section_return_p90_300s",
    "sol_return_300s",
    "sol_return_3600s",
    "sol_realized_volatility_300s",
    "sol_realized_volatility_3600s",
    "btc_return_3600s",
    "btc_realized_volatility_3600s",
    "graduation_count_300s",
    "graduation_count_3600s",
)


@dataclass(frozen=True)
class SwapEvent:
    epoch: int
    slot: int
    transaction_index: int
    signature: str
    side: str
    quote_amount: float
    price_quote: float
    trader: str | None = None
    liquidity_quote: float | None = None

    @property
    def order_key(self) -> tuple[int, int, int, str]:
        return self.epoch, self.slot, self.transaction_index, self.signature

    def validate(self) -> None:
        if self.epoch <= 0 or self.slot < 0 or self.transaction_index < -1:
            raise ValueError("swap ordering is invalid")
        if not self.signature or self.side not in {"buy", "sell"}:
            raise ValueError("swap identity or side is invalid")
        if self.quote_amount < 0 or self.price_quote <= 0:
            raise ValueError("swap amount or price is invalid")
        if self.liquidity_quote is not None and self.liquidity_quote <= 0:
            raise ValueError("liquidity must be positive when present")


@dataclass(frozen=True)
class CoinContext:
    migration_epoch: int
    campaign_start_epoch: int
    campaign_ordinal: int = 0
    prior_campaign_end_epoch: int | None = None
    graduation_price_quote: float | None = None
    campaign_start_price_quote: float | None = None
    total_supply: float | None = None

    def validate(self, observation_epoch: int) -> None:
        if not 0 < self.migration_epoch <= observation_epoch:
            raise ValueError("migration must be known by observation time")
        if not self.migration_epoch <= self.campaign_start_epoch <= observation_epoch:
            raise ValueError("campaign start must be causal")
        if self.campaign_ordinal < 0:
            raise ValueError("campaign ordinal cannot be negative")
        if self.prior_campaign_end_epoch is not None and not (
            self.migration_epoch <= self.prior_campaign_end_epoch <= self.campaign_start_epoch
        ):
            raise ValueError("prior campaign end must precede the current campaign")
        for value in (
            self.graduation_price_quote,
            self.campaign_start_price_quote,
            self.total_supply,
        ):
            if value is not None and value <= 0:
                raise ValueError("optional coin context values must be positive")


@dataclass(frozen=True)
class InitialBundleFeatures:
    """Static launch fingerprint known before the observation decision."""

    bundled_supply_pct: float
    largest_cluster_pct: float
    cluster_wallet_count: int
    confidence: float

    def validate(self) -> None:
        if not 0 <= self.bundled_supply_pct <= 100:
            raise ValueError("initial bundled supply must be in [0, 100]")
        if not 0 <= self.largest_cluster_pct <= 100:
            raise ValueError("largest cluster supply must be in [0, 100]")
        if self.cluster_wallet_count < 0:
            raise ValueError("cluster wallet count cannot be negative")
        if not 0 <= self.confidence <= 1:
            raise ValueError("bundle confidence must be in [0, 1]")


@dataclass(frozen=True)
class RawBar:
    start_epoch: int
    seconds: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class HABar:
    start_epoch: int
    seconds: int
    open: float
    high: float
    low: float
    close: float

    @property
    def direction(self) -> int:
        return 1 if self.close > self.open else -1 if self.close < self.open else 0


def _nan() -> float:
    return float("nan")


def _log_positive(value: float | None) -> float:
    return math.log(value) if value is not None and value > 0 else _nan()


def _signed_log(value: float) -> float:
    return math.copysign(math.log1p(abs(value)), value)


def _return(current: float, prior: float | None) -> float:
    return current / prior - 1.0 if prior is not None and prior > 0 else _nan()


def _events_in_window(events: list[SwapEvent], t: int, seconds: int) -> list[SwapEvent]:
    lower = t - seconds
    return [event for event in events if lower < event.epoch <= t]


def _price_at_or_before(events: list[SwapEvent], epoch: int) -> float | None:
    result = None
    for event in events:
        if event.epoch > epoch:
            break
        result = event.price_quote
    return result


def _five_second_closes(
    events: list[SwapEvent], t: int, seconds: int
) -> list[float]:
    """Causal five-second closes, carrying price through empty buckets."""

    start = t - seconds
    initial = _price_at_or_before(events, start)
    if initial is None:
        return []
    closes: list[float] = []
    cursor = 0
    current = initial
    for end in range(start + 5, t + 1, 5):
        while cursor < len(events) and events[cursor].epoch <= end:
            if events[cursor].epoch > start:
                current = events[cursor].price_quote
            cursor += 1
        closes.append(current)
    return closes


def _realized_volatility(closes: list[float]) -> float:
    if len(closes) < 2:
        return _nan()
    returns = [math.log(right / left) for left, right in zip(closes, closes[1:])]
    return statistics.pstdev(returns) if len(returns) > 1 else abs(returns[0])


def _directional_efficiency(closes: list[float]) -> float:
    if len(closes) < 2:
        return _nan()
    path = sum(abs(right - left) for left, right in zip(closes, closes[1:]))
    return abs(closes[-1] - closes[0]) / path if path > 0 else 0.0


def _quantile(values: list[float], probability: float) -> float:
    if not values:
        return _nan()
    ordered = sorted(values)
    index = max(0, math.ceil(probability * len(ordered)) - 1)
    return ordered[index]


def _raw_bars(events: list[SwapEvent], seconds: int, t: int) -> list[RawBar]:
    grouped: dict[int, list[SwapEvent]] = {}
    current_start = t - (t % seconds)
    for event in events:
        start = event.epoch - (event.epoch % seconds)
        if start >= current_start:
            continue
        grouped.setdefault(start, []).append(event)
    bars: list[RawBar] = []
    for start, rows in sorted(grouped.items()):
        prices = [row.price_quote for row in rows]
        bars.append(RawBar(start, seconds, prices[0], max(prices), min(prices), prices[-1]))
    return bars


def _ha_bars(raw: list[RawBar]) -> list[HABar]:
    result: list[HABar] = []
    for bar in raw:
        close = (bar.open + bar.high + bar.low + bar.close) / 4.0
        open_ = (
            (bar.open + bar.close) / 2.0
            if not result
            else (result[-1].open + result[-1].close) / 2.0
        )
        result.append(
            HABar(
                start_epoch=bar.start_epoch,
                seconds=bar.seconds,
                open=open_,
                high=max(bar.high, open_, close),
                low=min(bar.low, open_, close),
                close=close,
            )
        )
    return result


def _wick_features(open_: float, high: float, low: float, close: float) -> tuple[float, float, float]:
    range_ = high - low
    if range_ <= 0:
        return 0.0, 0.0, 0.0
    body = abs(close - open_) / range_
    upper = (high - max(open_, close)) / range_
    lower = (min(open_, close) - low) / range_
    return body, upper, lower


def _ha_features(events: list[SwapEvent], t: int, seconds: int, prefix: str) -> dict[str, float]:
    bars = _ha_bars(_raw_bars(events, seconds, t))
    if not bars:
        return {
            f"ha_{prefix}_direction": _nan(),
            f"ha_{prefix}_body_ratio": _nan(),
            f"ha_{prefix}_upper_wick_ratio": _nan(),
            f"ha_{prefix}_lower_wick_ratio": _nan(),
            f"ha_{prefix}_streak": _nan(),
        }
    bar = bars[-1]
    body, upper, lower = _wick_features(bar.open, bar.high, bar.low, bar.close)
    direction = bar.direction
    streak = 0
    if direction:
        for prior in reversed(bars):
            if prior.direction != direction:
                break
            streak += direction
    return {
        f"ha_{prefix}_direction": float(direction),
        f"ha_{prefix}_body_ratio": body,
        f"ha_{prefix}_upper_wick_ratio": upper,
        f"ha_{prefix}_lower_wick_ratio": lower,
        f"ha_{prefix}_streak": float(streak),
    }


def _completed_raw_1m_features(events: list[SwapEvent], t: int) -> dict[str, float]:
    bars = _raw_bars(events, 60, t)
    if not bars:
        return {name: _nan() for name in (
            "raw_1m_return", "raw_1m_range", "raw_1m_upper_wick_ratio", "raw_1m_lower_wick_ratio"
        )}
    bar = bars[-1]
    _, upper, lower = _wick_features(bar.open, bar.high, bar.low, bar.close)
    return {
        "raw_1m_return": _return(bar.close, bar.open),
        "raw_1m_range": (bar.high - bar.low) / bar.open,
        "raw_1m_upper_wick_ratio": upper,
        "raw_1m_lower_wick_ratio": lower,
    }


def _partial_features(events: list[SwapEvent], t: int, seconds: int, prefix: str) -> dict[str, float]:
    start = t - (t % seconds)
    rows = [event for event in events if start <= event.epoch <= t]
    if rows:
        prices = [event.price_quote for event in rows]
        return {
            f"partial_{prefix}_return": _return(prices[-1], prices[0]),
            f"partial_{prefix}_range": (max(prices) - min(prices)) / prices[0],
            f"partial_{prefix}_elapsed": float(t - start),
        }
    return {
        f"partial_{prefix}_return": _nan(),
        f"partial_{prefix}_range": _nan(),
        f"partial_{prefix}_elapsed": float(t - start),
    }


def build_feature_vector(
    events: Iterable[SwapEvent],
    *,
    observation_epoch: int,
    context: CoinContext,
    initial_bundle: InitialBundleFeatures | None = None,
    bundle_snapshot: BundleStateSnapshot | None = None,
    regime_features: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Build one feature row using only state available at ``observation_epoch``."""

    context.validate(observation_epoch)
    ordered = sorted(events, key=lambda event: event.order_key)
    for event in ordered:
        event.validate()
    causal = [event for event in ordered if event.epoch <= observation_epoch]
    if not causal:
        raise ValueError("no causal swap is available at observation time")
    current = causal[-1].price_quote
    result: dict[str, float] = {
        "log_market_cap_usd": _log_positive(
            current * context.total_supply if context.total_supply else None
        ),
        "log_seconds_since_last_swap": math.log1p(observation_epoch - causal[-1].epoch),
        "log_campaign_age": math.log1p(observation_epoch - context.campaign_start_epoch),
        "seconds_since_graduation": float(observation_epoch - context.migration_epoch),
        "seconds_since_prior_campaign": (
            float(context.campaign_start_epoch - context.prior_campaign_end_epoch)
            if context.prior_campaign_end_epoch is not None
            else _nan()
        ),
        "prior_campaign_count": float(context.campaign_ordinal),
        "return_since_graduation": _return(current, context.graduation_price_quote),
        "return_since_campaign_start": _return(current, context.campaign_start_price_quote),
    }
    campaign_events = [event for event in causal if event.epoch >= context.campaign_start_epoch]
    campaign_high = max(event.price_quote for event in campaign_events)
    result["drawdown_from_campaign_high"] = current / campaign_high - 1.0
    result["drawdown_from_known_lifetime_high"] = current / max(
        event.price_quote for event in causal
    ) - 1.0
    latest_liquidity = next(
        (event.liquidity_quote for event in reversed(causal) if event.liquidity_quote), None
    )
    result["log_liquidity"] = _log_positive(latest_liquidity)

    for seconds in PRICE_WINDOWS:
        result[f"return_{seconds}s"] = _return(
            current, _price_at_or_before(causal, observation_epoch - seconds)
        )
    for seconds in (30, 60, 300):
        rows = _events_in_window(causal, observation_epoch, seconds)
        prices = [event.price_quote for event in rows]
        closes = _five_second_closes(causal, observation_epoch, seconds)
        result[f"realized_volatility_{seconds}s"] = _realized_volatility(closes)
        result[f"high_low_range_{seconds}s"] = (
            max(prices) / min(prices) - 1.0 if prices else _nan()
        )
        result[f"directional_efficiency_{seconds}s"] = _directional_efficiency(closes)
    for seconds in (60, 300):
        rows = _events_in_window(causal, observation_epoch, seconds)
        high = max((event.price_quote for event in rows), default=current)
        result[f"drawdown_from_rolling_high_{seconds}s"] = current / high - 1.0
    for seconds in (15, 60):
        recent = _return(current, _price_at_or_before(causal, observation_epoch - seconds))
        previous_end = _price_at_or_before(causal, observation_epoch - seconds)
        previous_start = _price_at_or_before(causal, observation_epoch - 2 * seconds)
        prior = _return(previous_end, previous_start) if previous_end else _nan()
        result[f"price_acceleration_{seconds}s"] = recent - prior
    latest_high_epoch = max(
        event.epoch for event in campaign_events if event.price_quote == campaign_high
    )
    result["seconds_since_new_high"] = float(observation_epoch - latest_high_epoch)

    for seconds in FLOW_WINDOWS:
        rows = _events_in_window(causal, observation_epoch, seconds)
        buys = [event for event in rows if event.side == "buy"]
        sells = [event for event in rows if event.side == "sell"]
        buy_quote = sum(event.quote_amount for event in buys)
        sell_quote = sum(event.quote_amount for event in sells)
        gross = buy_quote + sell_quote
        result[f"log_buy_quote_{seconds}s"] = math.log1p(buy_quote)
        result[f"log_sell_quote_{seconds}s"] = math.log1p(sell_quote)
        result[f"buy_share_{seconds}s"] = buy_quote / gross if gross else 0.5
        if seconds in (15, 30, 60, 300):
            result[f"signed_log_net_quote_{seconds}s"] = _signed_log(buy_quote - sell_quote)
        if seconds in (15, 60, 300):
            result[f"buy_tx_count_{seconds}s"] = float(len(buys))
            result[f"sell_tx_count_{seconds}s"] = float(len(sells))
        if seconds in (60, 300):
            buyer_set = {event.trader for event in buys if event.trader}
            seller_set = {event.trader for event in sells if event.trader}
            result[f"unique_buyers_{seconds}s"] = float(len(buyer_set))
            result[f"unique_sellers_{seconds}s"] = float(len(seller_set))
            result[f"net_buyer_count_{seconds}s"] = float(len(buyer_set) - len(seller_set))
            historical_buyers = {
                event.trader for event in campaign_events
                if event.side == "buy" and event.trader and event.epoch <= observation_epoch - seconds
            }
            new = buyer_set - historical_buyers
            result[f"new_buyer_share_{seconds}s"] = (
                len(new) / len(buyer_set) if buyer_set else 0.0
            )
            result[f"repeat_buyer_share_{seconds}s"] = (
                1.0 - result[f"new_buyer_share_{seconds}s"] if buyer_set else 0.0
            )
            sizes = [event.quote_amount for event in rows]
            result[f"median_trade_quote_{seconds}s"] = statistics.median(sizes) if sizes else 0.0
            result[f"p90_trade_quote_{seconds}s"] = _quantile(sizes, 0.90) if sizes else 0.0
            by_wallet: dict[str, float] = {}
            for event in rows:
                if event.trader:
                    by_wallet[event.trader] = by_wallet.get(event.trader, 0.0) + event.quote_amount
            ranked = sorted(by_wallet.values(), reverse=True)
            result[f"top_wallet_volume_share_{seconds}s"] = ranked[0] / gross if ranked and gross else 0.0
            result[f"top5_wallet_volume_share_{seconds}s"] = sum(ranked[:5]) / gross if gross else 0.0

    for seconds in (15, 60):
        recent = _events_in_window(causal, observation_epoch, seconds)
        prior = [
            event for event in causal
            if observation_epoch - 2 * seconds < event.epoch <= observation_epoch - seconds
        ]
        for side in ("buy", "sell"):
            recent_volume = sum(event.quote_amount for event in recent if event.side == side)
            prior_volume = sum(event.quote_amount for event in prior if event.side == side)
            result[f"{side}_volume_acceleration_{seconds}s"] = math.log(
                (recent_volume + 1e-9) / (prior_volume + 1e-9)
            )
        buy_quote = sum(event.quote_amount for event in recent if event.side == "buy")
        sell_quote = sum(event.quote_amount for event in recent if event.side == "sell")
        gross = buy_quote + sell_quote
        net = buy_quote - sell_quote
        displacement = result[f"return_{seconds}s"]
        result[f"price_response_per_net_flow_{seconds}s"] = (
            displacement / abs(net) if net and not math.isnan(displacement) else 0.0
        )
        result[f"price_response_per_gross_flow_{seconds}s"] = (
            displacement / gross if gross and not math.isnan(displacement) else 0.0
        )
        result[f"net_flow_over_liquidity_{seconds}s"] = (
            net / latest_liquidity if latest_liquidity else _nan()
        )
        result[f"turnover_over_liquidity_{seconds}s"] = (
            gross / latest_liquidity if latest_liquidity else _nan()
        )
    # Five-minute normalized flow fields are also part of the contract.
    rows300 = _events_in_window(causal, observation_epoch, 300)
    net300 = sum(event.quote_amount if event.side == "buy" else -event.quote_amount for event in rows300)
    gross300 = sum(event.quote_amount for event in rows300)
    result["net_flow_over_liquidity_300s"] = net300 / latest_liquidity if latest_liquidity else _nan()
    result["turnover_over_liquidity_300s"] = gross300 / latest_liquidity if latest_liquidity else _nan()

    result.update(_completed_raw_1m_features(causal, observation_epoch))
    result.update(_ha_features(causal, observation_epoch, 60, "1m"))
    result.update(_ha_features(causal, observation_epoch, 300, "5m"))
    result.update(_partial_features(causal, observation_epoch, 60, "1m"))
    result.update(_partial_features(causal, observation_epoch, 300, "5m"))

    if initial_bundle is not None:
        initial_bundle.validate()
        result.update({
            "initial_bundled_supply_pct": initial_bundle.bundled_supply_pct,
            "initial_largest_cluster_pct": initial_bundle.largest_cluster_pct,
            "initial_cluster_wallet_count": float(initial_bundle.cluster_wallet_count),
            "bundle_fingerprint_confidence": initial_bundle.confidence,
        })
    else:
        result.update({
            "initial_bundled_supply_pct": _nan(),
            "initial_largest_cluster_pct": _nan(),
            "initial_cluster_wallet_count": _nan(),
            "bundle_fingerprint_confidence": _nan(),
        })

    if bundle_snapshot is not None:
        if bundle_snapshot.observation_epoch != observation_epoch:
            raise ValueError("bundle snapshot timestamp does not match feature row")
        result.update(bundle_snapshot.feature_values())
    else:
        result.update({
            "bundle_state_available": 0.0,
            "bundle_known_owner_remaining_supply_pct": _nan(),
            "bundle_known_owner_retention_pct": _nan(),
            "bundle_unattributed_outflow_supply_pct": _nan(),
            "bundle_tracked_owner_count": _nan(),
            "bundle_tracked_account_count": _nan(),
            "bundle_seconds_since_last_event": _nan(),
        })
    regime_features = regime_features or {}
    unknown_regime = set(regime_features) - set(REGIME_FEATURE_NAMES)
    if unknown_regime:
        raise ValueError(f"unknown regime features: {sorted(unknown_regime)}")
    result.update({
        name: float(regime_features[name]) if name in regime_features else _nan()
        for name in REGIME_FEATURE_NAMES
    })
    hour = datetime.fromtimestamp(observation_epoch, timezone.utc).hour
    angle = 2.0 * math.pi * hour / 24.0
    result["hour_sin"] = math.sin(angle)
    result["hour_cos"] = math.cos(angle)
    return result
