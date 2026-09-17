"""Recorded swap prices and flow, with no curve-price reconstruction."""
from collections import defaultdict, deque
from dataclasses import replace

from .config import FeatureConfig, OBSERVED_SCHEMA, OBSERVED_CLEAN_SCHEMA
from .contracts import FunnelSnapshot, SwapEvent
from .curve_materialize import resolve_tape
from .features import CausalFeatureBuilder
from .historical_materialize import HistoricalGateConfig, HistoricalRetirementConfig, BUNDLE_REFRESH_SECONDS
from .trajectory import trajectory_from_frames


def materialize_observed_campaign(seed, raw_rows, coverage, timeline, *, horizon_end_epoch,
                                 price_quality: bool = False):
    rows = resolve_tape(raw_rows, coverage)  # Ordering/dedup only; virtual state is NOT consulted below.
    if not price_quality and any(not s.price_usable for row in rows for s in row.transaction.swaps):
        raise ValueError("unpriced flow requires the price-quality schema")
    gate, retirement = HistoricalGateConfig(), HistoricalRetirementConfig()
    trailing = deque()
    buy = sell = 0.
    activation = None
    price = None
    supply = timeline.total_supply  # Launch estimate, not a future peak/price-derived field.
    for index, row in enumerate(rows):
        if row.epoch < seed.migrated_epoch:
            continue
        tx = row.transaction
        if tx.total_supply is not None:
            supply = tx.total_supply
        for swap in tx.swaps:
            trailing.append((row.epoch, swap.side, swap.quote_usd))
            buy += swap.quote_usd if swap.side == "buy" else 0.
            sell += swap.quote_usd if swap.side == "sell" else 0.
            if swap.price_usable:
                price = swap.execution_price_usd
        while trailing and trailing[0][0] < row.epoch - gate.rolling_seconds:
            _, side, amount = trailing.popleft()
            buy -= amount if side == "buy" else 0.
            sell -= amount if side == "sell" else 0.
        if price is None or not any(s.price_usable for s in tx.swaps) or not coverage.complete(row.epoch - 300, row.epoch + 1):
            continue
        mcap = price * supply
        share = buy / (buy + sell) if buy + sell > 0 else 0.
        if (gate.minimum_market_cap_usd <= mcap <= gate.maximum_market_cap_usd
                and buy >= max(gate.absolute_buy_volume_5m_usd, gate.buy_volume_to_market_cap * mcap)
                and share >= gate.minimum_buy_share):
            activation = FunnelSnapshot(row.epoch * 1000, "historical_observed_swaps", mcap,
                tx.real_quote_reserve_usd * 2, buy, sell, share)
            activation_index = index
            break
    if activation is None:
        return None, {"status": "no_observed_gate_activation"}
    start = activation.activated_at_ms // 1000
    info = {"activation_epoch": start, "old_seed_epoch": seed.trigger_epoch,
            "activation_shift_seconds": start - seed.trigger_epoch,
            "pre_activation_history_complete": coverage.complete(seed.migrated_epoch, start + 1),
            "selection_scope": "first_verified_gate_in_available_coverage_not_proven_first_lifetime_gate"}
    bundle = current_bundle = timeline.estimate(start)
    schema = OBSERVED_CLEAN_SCHEMA if price_quality else OBSERVED_SCHEMA
    features = FeatureConfig(schema_version=schema)
    builder = CausalFeatureBuilder(activation, bundle, features)
    state = rows[activation_index]
    # Complete the atomic activation second before starting the first full frame.
    for row in rows[activation_index + 1:]:
        if row.epoch > start:
            break
        state = row
        for swap in row.transaction.swaps:
            if swap.price_usable:
                price = swap.execution_price_usd
        if row.transaction.total_supply is not None:
            supply = row.transaction.total_supply
    by_second = defaultdict(list)
    for row in rows:
        if start < row.epoch < horizon_end_epoch:
            by_second[row.epoch].append(row)
    rolling = deque((row.epoch, swap.quote_usd) for row in rows
                    if start - 300 <= row.epoch <= start for swap in row.transaction.swaps)
    volume = sum(amount for _, amount in rolling)
    below_since = quiet_since = None
    next_bundle = start + BUNDLE_REFRESH_SECONDS
    frames = []
    reason = None
    for epoch in range(start + 1, horizon_end_epoch):
        if not coverage.complete(epoch, epoch + 1):
            return None, {**info, "status": "missing_market_coverage", "first_uncovered_epoch": epoch}
        events = []
        for row in by_second.get(epoch, ()):
            state = row
            if row.transaction.total_supply is not None:
                supply = row.transaction.total_supply
            for swap in row.transaction.swaps:
                if swap.price_usable:
                    price = swap.execution_price_usd
                rolling.append((epoch, swap.quote_usd))
                volume += swap.quote_usd
                events.append(SwapEvent(epoch * 1000, f"{row.transaction.signature}:{swap.ordinal}",
                    row.transaction.slot, seed.mint, seed.pool, swap.side, swap.token_amount,
                    swap.quote_usd, swap.execution_price_usd, swap.trader,
                    price_usable=swap.price_usable))
        while rolling and rolling[0][0] < epoch - 300:
            volume -= rolling.popleft()[1]
        tx = state.transaction
        mcap = price * supply
        below_since = (epoch if below_since is None else below_since) if mcap < retirement.market_cap_floor_usd else None
        quiet = volume < max(retirement.absolute_volume_usd, retirement.volume_to_market_cap * mcap)
        quiet_since = (epoch if quiet_since is None else quiet_since) if quiet else None
        if epoch >= next_bundle:
            current_bundle = timeline.estimate(epoch)
            next_bundle = epoch + BUNDLE_REFRESH_SECONDS
        # Flags mean a new observed trade AND positive physical reserves, not a
        # guarantee that an arbitrary-sized hypothetical order can execute.
        eligible = any(e.price_usable for e in events) and tx.real_quote_reserve_usd > 0 and tx.token_reserve > 0
        frames.append(builder.push_second(epoch * 1000, events,
            market_cap_usd=mcap, liquidity_usd=2 * tx.real_quote_reserve_usd,
            mark_price_usd=price, buy_price_usd=price if eligible else 0.,
            sell_price_usd=price if eligible else 0., token_reserve=tx.token_reserve,
            quote_reserve_usd=tx.real_quote_reserve_usd, executable_buy=eligible,
            executable_sell=eligible, collector_healthy=True, bundle=current_bundle))
        if below_since is not None and epoch - below_since + 1 >= retirement.seconds_below_floor:
            reason = "five_minutes_below_70k"
        elif quiet_since is not None and epoch - quiet_since + 1 >= retirement.seconds_without_meaningful_volume:
            reason = "thirty_minutes_without_meaningful_volume"
        if reason:
            break
    if reason is None:
        return None, {**info, "status": "needs_extension", "complete_through_epoch": horizon_end_epoch}
    trajectory = trajectory_from_frames(f"observed-{seed.mint}-{start}", seed.mint,
        "historical_observed_swaps", schema, builder.names, frames, activation, bundle, reason)
    trajectory.virtual_quote_reserves_usd = None  # Not required or represented by this experiment.
    trajectory.validate()
    return trajectory, {**info, "status": "terminal", "seconds": len(frames),
                        "retirement_reason": reason, "retired_epoch": epoch}
