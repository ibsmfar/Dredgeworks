"""Causal historical reconstruction from authenticated, atomic PumpSwap events.

Kept separate from the retired physical-only materializer. A source gap breaks
carried curve knowledge; a missing virtual reserve is never an inferred zero.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, replace
import math
from typing import Sequence

from .config import FeatureConfig
from .contracts import FunnelSnapshot, SwapEvent, Trajectory
from .curve_decode import CurveTransaction
from .execution import constant_product_buy_with_quote, constant_product_sell_tokens
from .features import CausalFeatureBuilder
from .historical_materialize import (
    Activation, BundleTimeline, CandidateSeed, CoverageLedger,
    HistoricalGateConfig, HistoricalRetirementConfig, BUNDLE_REFRESH_SECONDS,
)
from .trajectory import trajectory_from_frames

CURVE_CONTRACT = "atomic-events-real-virtual-causal-supply-v1"


@dataclass(frozen=True)
class OrderedCurve:
    transaction: CurveTransaction
    transaction_index: int
    quote_conversion_usd: float

    @property
    def epoch(self) -> int:
        return self.transaction.timestamp_ms // 1000

    @property
    def order_key(self) -> tuple:
        tx = self.transaction
        return tx.timestamp_ms, tx.slot, self.transaction_index, tx.signature

    @property
    def price_usd(self) -> float:
        tx = self.transaction
        if tx.virtual_quote_reserve_usd is None:
            raise ValueError("curve reserve is unknown")
        effective = tx.real_quote_reserve_usd + tx.virtual_quote_reserve_usd
        if tx.token_reserve <= 0 or tx.real_quote_reserve_usd <= 0 or effective <= 0:
            return 0.0
        return effective / tx.token_reserve


def resolve_tape(rows: Sequence[OrderedCurve], coverage: CoverageLedger) -> list[OrderedCurve]:
    """Deduplicate with conflict checks, validate order, then carry known state."""
    unique: dict[str, OrderedCurve] = {}
    for row in rows:
        previous = unique.setdefault(row.transaction.signature, row)
        if previous != row:
            raise ValueError("conflicting duplicate curve transaction")
    ordered = sorted(unique.values(), key=lambda row: row.order_key)
    slots: dict[int, list[int]] = defaultdict(list)
    for row in ordered:
        slots[row.transaction.slot].append(row.transaction_index)
    for slot, indices in slots.items():
        if len(indices) > 1 and (min(indices) < 0 or len(set(indices)) != len(indices)):
            raise ValueError(f"unverified within-slot transaction order at slot {slot}")
    if any(a.transaction.slot > b.transaction.slot for a, b in zip(ordered, ordered[1:])):
        raise ValueError("block timestamps contradict slot ordering")
    virtual_quote = supply = None
    previous_epoch = None
    resolved = []
    for row in ordered:
        tx = row.transaction
        if not math.isfinite(row.quote_conversion_usd) or row.quote_conversion_usd <= 0:
            raise ValueError("invalid quote conversion")
        if previous_epoch is not None and not coverage.complete(previous_epoch, row.epoch + 1):
            virtual_quote = supply = None
        if tx.virtual_quote_reserve_usd is not None:
            virtual_quote = tx.virtual_quote_reserve_usd / row.quote_conversion_usd
        if tx.total_supply is not None:
            if not math.isfinite(tx.total_supply) or tx.total_supply <= 0:
                raise ValueError("invalid causal token supply")
            supply = tx.total_supply
        resolved.append(replace(row, transaction=replace(
            tx, virtual_quote_reserve_usd=(None if virtual_quote is None else
                                         virtual_quote * row.quote_conversion_usd),
            total_supply=supply)))
        previous_epoch = row.epoch
    return resolved


def find_curve_activation(rows: Sequence[OrderedCurve], seed: CandidateSeed,
                          coverage: CoverageLedger,
                          config: HistoricalGateConfig | None = None) -> Activation | None:
    gate = config or HistoricalGateConfig()
    trailing = deque()
    buy = sell = 0.0
    for index, row in enumerate(rows):
        if row.epoch < seed.migrated_epoch:
            continue
        # One atomic transaction can contain buys AND sells. Accumulate all of
        # them before testing the gate against its final curve, never an
        # intermediate state which an outside trader could not observe.
        for swap in row.transaction.swaps:
            trailing.append((row.epoch, swap.side, swap.quote_usd))
            if swap.side == "buy":
                buy += swap.quote_usd
            else:
                sell += swap.quote_usd
        lower = row.epoch - gate.rolling_seconds
        while trailing and trailing[0][0] < lower:
            _, side, amount = trailing.popleft()
            if side == "buy":
                buy -= amount
            else:
                sell -= amount
        tx = row.transaction
        if tx.virtual_quote_reserve_usd is None or tx.total_supply is None:
            continue
        if not coverage.complete(lower, row.epoch + 1):
            continue
        mcap = row.price_usd * tx.total_supply
        share = buy / (buy + sell) if buy + sell > 0 else 0.0
        if (gate.minimum_market_cap_usd <= mcap <= gate.maximum_market_cap_usd
                and buy >= max(gate.absolute_buy_volume_5m_usd,
                               gate.buy_volume_to_market_cap * mcap)
                and share >= gate.minimum_buy_share):
            return Activation(index, row.epoch, row.price_usd, mcap,
                              2 * tx.real_quote_reserve_usd, buy, sell, share)
    return None


def materialize_curve_campaign(seed: CandidateSeed, raw_rows: Sequence[OrderedCurve],
                               coverage: CoverageLedger, timeline: BundleTimeline, *,
                               horizon_end_epoch: int,
                               gate_config: HistoricalGateConfig | None = None,
                               retirement_config: HistoricalRetirementConfig | None = None,
                               feature_config: FeatureConfig | None = None,
                               ) -> tuple[Trajectory | None, dict]:
    rows = resolve_tape(raw_rows, coverage)
    activation = find_curve_activation(rows, seed, coverage, gate_config)
    if activation is None:
        return None, {"status": "no_verified_gate_activation"}
    info = {"activation_epoch": activation.epoch,
            "old_seed_epoch": seed.trigger_epoch,
            "activation_shift_seconds": activation.epoch - seed.trigger_epoch}
    # Do not assert an observed first entry if an earlier unobserved interval
    # could have contained the actual gate crossing.
    if not coverage.complete(seed.migrated_epoch, activation.epoch + 1):
        return None, {**info, "status": "missing_pre_activation_coverage"}
    retirement = retirement_config or HistoricalRetirementConfig()
    features = feature_config or FeatureConfig()
    initial = [row for row in rows if row.epoch <= activation.epoch]
    state = initial[-1]
    current_bundle = bundle = timeline.estimate(activation.epoch)
    next_bundle_refresh = activation.epoch + BUNDLE_REFRESH_SECONDS
    snapshot = FunnelSnapshot(activation.epoch * 1000, "historical_helius_curve",
                              activation.market_cap_usd, activation.liquidity_usd,
                              activation.rolling_buy_usd, activation.rolling_sell_usd,
                              activation.buy_share)
    builder = CausalFeatureBuilder(snapshot, bundle, features)
    by_second = defaultdict(list)
    for row in rows:
        if activation.epoch < row.epoch < horizon_end_epoch:
            by_second[row.epoch].append(row)
    rolling = deque((row.epoch, swap.quote_usd) for row in initial
                    if row.epoch >= activation.epoch - retirement.rolling_seconds
                    for swap in row.transaction.swaps)
    rolling_total = sum(amount for _, amount in rolling)
    below_since = quiet_since = None
    frames = []
    retired_reason = None
    for epoch in range(activation.epoch + 1, horizon_end_epoch):
        if not coverage.complete(epoch, epoch + 1):
            return None, {**info, "status": "missing_market_coverage", "first_uncovered_epoch": epoch}
        events = []
        for row in by_second.get(epoch, ()):
            state = row
            for swap in row.transaction.swaps:
                rolling.append((epoch, swap.quote_usd))
                rolling_total += swap.quote_usd
                events.append(SwapEvent(epoch * 1000,
                    f"{row.transaction.signature}:{swap.ordinal}", row.transaction.slot,
                    seed.mint, seed.pool, swap.side, swap.token_amount, swap.quote_usd,
                    swap.execution_price_usd, swap.trader))
        tx = state.transaction
        if tx.virtual_quote_reserve_usd is None or tx.total_supply is None:
            return None, {**info, "status": "missing_curve_state", "epoch": epoch}
        price = state.price_usd
        mcap = price * tx.total_supply
        while rolling and rolling[0][0] < epoch - retirement.rolling_seconds:
            _, amount = rolling.popleft()
            rolling_total -= amount
        below_since = (epoch if below_since is None else below_since) if mcap < retirement.market_cap_floor_usd else None
        meaningful = max(retirement.absolute_volume_usd, retirement.volume_to_market_cap * mcap)
        quiet_since = (epoch if quiet_since is None else quiet_since) if rolling_total < meaningful else None
        if epoch >= next_bundle_refresh:
            current_bundle = timeline.estimate(epoch)
            next_bundle_refresh = epoch + BUNDLE_REFRESH_SECONDS
        kwargs = {"virtual_quote_reserve_usd": tx.virtual_quote_reserve_usd}
        buy = constant_product_buy_with_quote(features.standardized_trade_usd,
            tx.token_reserve, tx.real_quote_reserve_usd, **kwargs)
        sell = constant_product_sell_tokens(features.standardized_trade_usd / max(price, 1e-12),
            tx.token_reserve, tx.real_quote_reserve_usd, **kwargs)
        frames.append(builder.push_second(epoch * 1000, events,
            market_cap_usd=mcap, liquidity_usd=2 * tx.real_quote_reserve_usd,
            mark_price_usd=price, buy_price_usd=buy.average_price_usd if buy else 0,
            sell_price_usd=sell.average_price_usd if sell else 0,
            token_reserve=tx.token_reserve, quote_reserve_usd=tx.real_quote_reserve_usd,
            executable_buy=buy is not None, executable_sell=sell is not None,
            collector_healthy=True, bundle=current_bundle, **kwargs))
        if below_since is not None and epoch - below_since + 1 >= retirement.seconds_below_floor:
            retired_reason = "five_minutes_below_70k"
        elif quiet_since is not None and epoch - quiet_since + 1 >= retirement.seconds_without_meaningful_volume:
            retired_reason = "thirty_minutes_without_meaningful_volume"
        if retired_reason:
            break
    if not retired_reason:
        return None, {**info, "status": "needs_extension", "complete_through_epoch": horizon_end_epoch}
    trajectory = trajectory_from_frames(f"curve-{seed.mint}-{activation.epoch}", seed.mint,
        "historical_helius_curve", features.schema_version, builder.names, frames,
        snapshot, bundle, retired_reason)
    return trajectory, {**info, "status": "terminal", "retired_epoch": epoch,
                        "retirement_reason": retired_reason, "seconds": len(frames)}
