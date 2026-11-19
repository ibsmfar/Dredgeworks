from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from math import log1p
from typing import Iterable

import numpy as np

from .config import FeatureConfig, OBSERVED_SCHEMAS
from .contracts import BundleEstimate, FunnelSnapshot, MarketFrame, SwapEvent


BASE_FEATURES = (
    "log_price_usd",
    "log_market_cap_usd",
    "log_liquidity_usd",
    "return_1s",
    "return_from_activation",
    "drawdown_from_campaign_high",
    "distance_from_campaign_low",
    "range_1s",
    "log_seconds_since_swap",
    "log_campaign_age_seconds",
    "price_stale",
    "known_trader_fraction_1s",
    "current_to_activation_mcap_ratio",
    "activation_log_buy_volume_5m_usd",
    "activation_log_sell_volume_5m_usd",
    "activation_buy_share_5m",
    "bundle_launch_supply_fraction",
    "bundle_remaining_supply_fraction",
    "bundle_recently_sold_or_transferred_fraction",
    "log_bundle_wallet_count",
    "signed_log_virtual_to_real_quote_ratio",
)

WINDOW_FEATURES = (
    "log_buy_usd",
    "log_sell_usd",
    "log_total_usd",
    "net_flow_fraction",
    "buy_share",
    "log_trade_count",
    "log_unique_buyers",
    "log_unique_sellers",
    "new_participant_share",
    "price_return",
    "realized_volatility",
    "directional_efficiency",
    "turnover_to_mcap",
    "top1_flow_share",
    "top5_flow_share",
    "log_mean_trade_usd",
    "log_p90_trade_usd",
    "log_max_trade_usd",
    "zero_activity_fraction",
)


def feature_names(config: FeatureConfig) -> tuple[str, ...]:
    names = list(BASE_FEATURES)
    if config.schema_version in OBSERVED_SCHEMAS:
        names.remove("signed_log_virtual_to_real_quote_ratio")
    for window in config.rolling_windows_seconds:
        names.extend(f"w{window}_{name}" for name in WINDOW_FEATURES)
    return tuple(names)


@dataclass
class _Second:
    timestamp_ms: int
    price: float
    high: float
    low: float
    return_1s: float
    mcap: float
    buy_usd: float
    sell_usd: float
    buy_count: int
    sell_count: int
    buyers: set[str]
    sellers: set[str]
    new_participants: int
    known_trades: int
    trade_sizes: list[float]
    wallet_flow: Counter[str]


class CausalFeatureBuilder:
    """Turns completed one-second buckets into the pool-state-aware causal stream."""

    def __init__(
        self,
        activation: FunnelSnapshot,
        bundle: BundleEstimate,
        config: FeatureConfig | None = None,
    ) -> None:
        self.config = config or FeatureConfig()
        self.config.validate()
        activation.validate()
        bundle.validate()
        self.activation = activation
        self.bundle = bundle
        self.names = feature_names(self.config)
        self._seconds: deque[_Second] = deque(maxlen=max(self.config.rolling_windows_seconds))
        self._participants: set[str] = set()
        self._last_timestamp_ms: int | None = None
        self._last_price: float | None = None
        self._last_swap_ms: int | None = None
        self._campaign_high: float | None = None
        self._campaign_low: float | None = None

    def push_second(
        self,
        timestamp_ms: int,
        events: Iterable[SwapEvent],
        *,
        market_cap_usd: float,
        liquidity_usd: float,
        mark_price_usd: float,
        buy_price_usd: float,
        sell_price_usd: float,
        token_reserve: float,
        quote_reserve_usd: float,
        executable_buy: bool,
        executable_sell: bool,
        collector_healthy: bool = True,
        bundle: BundleEstimate | None = None,
        virtual_quote_reserve_usd: float = 0.0,
    ) -> MarketFrame:
        if timestamp_ms % 1_000:
            raise ValueError("frame timestamp must be aligned to a UTC second")
        if self._last_timestamp_ms is not None and timestamp_ms != self._last_timestamp_ms + 1_000:
            raise ValueError("frames must be supplied exactly once per contiguous second")
        if bundle is not None:
            bundle.validate()
            self.bundle = bundle
        events = tuple(events)
        for event in events:
            event.validate()
            if not timestamp_ms <= event.timestamp_ms < timestamp_ms + 1_000:
                raise ValueError("event is outside the completed second bucket")

        prices = [event.price_usd for event in events if event.price_usable]
        # The caller supplies the final reserve state. A swap followed by a
        # liquidity withdrawal in the same second must retain the withdrawal.
        price = mark_price_usd
        if price < 0:
            raise ValueError("a causal mark cannot be negative")
        previous_price = self._last_price if self._last_price is not None else price
        if previous_price > 0:
            second_return = price / previous_price - 1.0
        elif price > 0:
            # A pool returning after a zero-liquidity state has no mathematically
            # defined percentage return from zero. The absolute price, mcap and
            # liquidity features carry the recovery; keep this transition finite.
            second_return = 1.0
        else:
            second_return = 0.0
        high = max([price, *prices])
        low = min([price, *prices])
        self._campaign_high = high if self._campaign_high is None else max(self._campaign_high, high)
        self._campaign_low = low if self._campaign_low is None else min(self._campaign_low, low)

        buyers: set[str] = set()
        sellers: set[str] = set()
        wallet_flow: Counter[str] = Counter()
        new_participants = 0
        known_trades = 0
        for event in events:
            if event.trader:
                known_trades += 1
                if event.trader not in self._participants:
                    new_participants += 1
                    self._participants.add(event.trader)
                (buyers if event.side == "buy" else sellers).add(event.trader)
                wallet_flow[event.trader] += event.quote_usd
        if events:
            self._last_swap_ms = max(event.timestamp_ms for event in events)

        second = _Second(
            timestamp_ms=timestamp_ms,
            price=price,
            high=high,
            low=low,
            return_1s=second_return,
            mcap=market_cap_usd,
            buy_usd=sum(event.quote_usd for event in events if event.side == "buy"),
            sell_usd=sum(event.quote_usd for event in events if event.side == "sell"),
            buy_count=sum(event.side == "buy" for event in events),
            sell_count=sum(event.side == "sell" for event in events),
            buyers=buyers,
            sellers=sellers,
            new_participants=new_participants,
            known_trades=known_trades,
            trade_sizes=[event.quote_usd for event in events],
            wallet_flow=wallet_flow,
        )
        self._seconds.append(second)

        since_swap = (
            max(0.0, (timestamp_ms + 999 - self._last_swap_ms) / 1_000)
            if self._last_swap_ms is not None
            else (timestamp_ms - self.activation.activated_at_ms) / 1_000 + 1
        )
        values: list[float] = [
            log1p(price),
            log1p(max(market_cap_usd, 0.0)),
            log1p(max(liquidity_usd, 0.0)),
            second_return,
            market_cap_usd / self.activation.market_cap_usd - 1.0,
            price / max(self._campaign_high, 1e-18) - 1.0,
            (
                price / self._campaign_low - 1.0
                if self._campaign_low > 0
                else (1.0 if price > 0 else 0.0)
            ),
            high / low - 1.0 if low > 0 else (1.0 if high > 0 else 0.0),
            log1p(since_swap),
            log1p(max(0.0, (timestamp_ms - self.activation.activated_at_ms) / 1_000)),
            float(not prices),
            known_trades / len(events) if events else 0.0,
            market_cap_usd / self.activation.market_cap_usd,
            log1p(self.activation.rolling_buy_volume_5m_usd),
            log1p(self.activation.rolling_sell_volume_5m_usd),
            self.activation.buy_share_5m,
            self.bundle.launch_supply_pct / 100.0,
            self.bundle.remaining_supply_pct / 100.0,
            self.bundle.recently_sold_or_transferred_pct / 100.0,
            log1p(self.bundle.attributed_wallet_count),
            float(np.sign(virtual_quote_reserve_usd)) * log1p(
                abs(virtual_quote_reserve_usd) / max(quote_reserve_usd, 1e-12)),
        ]
        if self.config.schema_version in OBSERVED_SCHEMAS:
            values.pop()  # No curve inference or fictional zero-valued curve input.
        for window in self.config.rolling_windows_seconds:
            values.extend(self._window_values(window))
        vector = np.asarray(values, dtype=np.float32)
        frame = MarketFrame(
            timestamp_ms=timestamp_ms,
            features=vector,
            mark_price_usd=price,
            buy_price_usd=buy_price_usd,
            sell_price_usd=sell_price_usd,
            token_reserve=token_reserve,
            quote_reserve_usd=quote_reserve_usd,
            executable_buy=executable_buy,
            executable_sell=executable_sell,
            collector_healthy=collector_healthy,
            virtual_quote_reserve_usd=virtual_quote_reserve_usd,
        )
        frame.validate(len(self.names))
        self._last_timestamp_ms = timestamp_ms
        self._last_price = price
        return frame

    def _window_values(self, window: int) -> list[float]:
        seconds = list(self._seconds)[-window:]
        buy = sum(second.buy_usd for second in seconds)
        sell = sum(second.sell_usd for second in seconds)
        total = buy + sell
        trades = [size for second in seconds for size in second.trade_sizes]
        buyers = set().union(*(second.buyers for second in seconds)) if seconds else set()
        sellers = set().union(*(second.sellers for second in seconds)) if seconds else set()
        wallet_flow: Counter[str] = Counter()
        for second in seconds:
            wallet_flow.update(second.wallet_flow)
        ordered_wallet = sorted(wallet_flow.values(), reverse=True)
        returns = np.asarray([second.return_1s for second in seconds], dtype=np.float64)
        gross_path = float(np.abs(returns).sum())
        if len(seconds) <= 1:
            price_return = 0.0
        elif seconds[0].price > 0:
            price_return = seconds[-1].price / seconds[0].price - 1.0
        else:
            price_return = 1.0 if seconds[-1].price > 0 else 0.0
        new_count = sum(second.new_participants for second in seconds)
        known_count = sum(second.known_trades for second in seconds)
        mcap = seconds[-1].mcap if seconds else 0.0
        return [
            log1p(buy),
            log1p(sell),
            log1p(total),
            (buy - sell) / max(total, 1.0),
            buy / total if total else 0.0,
            log1p(len(trades)),
            log1p(len(buyers)),
            log1p(len(sellers)),
            new_count / known_count if known_count else 0.0,
            price_return,
            float(np.sqrt(np.square(returns).mean())) if len(returns) else 0.0,
            abs(price_return) / gross_path if gross_path else 0.0,
            total / max(mcap, 1.0),
            ordered_wallet[0] / total if ordered_wallet and total else 0.0,
            sum(ordered_wallet[:5]) / total if total else 0.0,
            log1p(float(np.mean(trades))) if trades else 0.0,
            log1p(float(np.percentile(trades, 90))) if trades else 0.0,
            log1p(max(trades)) if trades else 0.0,
            sum(not second.trade_sizes for second in seconds) / max(len(seconds), 1),
        ]
