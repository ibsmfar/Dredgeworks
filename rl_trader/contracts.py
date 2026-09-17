from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np


@dataclass(frozen=True)
class SwapEvent:
    """One causally observed executable swap."""

    timestamp_ms: int
    signature: str
    slot: int
    mint: str
    pool: str
    side: str
    token_amount: float
    quote_usd: float
    price_usd: float
    trader: str | None = None
    token_reserve: float | None = None
    quote_reserve_usd: float | None = None
    price_usable: bool = True

    def validate(self) -> None:
        if self.side not in {"buy", "sell"}:
            raise ValueError("side must be buy or sell")
        if self.timestamp_ms < 0 or self.slot < 0:
            raise ValueError("timestamp and slot must be non-negative")
        for name in ("token_amount", "quote_usd", "price_usd"):
            value = getattr(self, name)
            allow_zero = not self.price_usable and name in {"quote_usd", "price_usd"}
            if not np.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
                raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class BundleEstimate:
    """Best causal point estimates supplied to the policy.

    These are deliberately estimates without policy-facing confidence fields.
    A failed estimator must prevent trajectory admission rather than constructing
    this object with zeros.
    """

    launch_supply_pct: float
    remaining_supply_pct: float
    recently_sold_or_transferred_pct: float
    attributed_wallet_count: int
    calculated_at_ms: int
    estimator_version: str

    def validate(self) -> None:
        for name in (
            "launch_supply_pct",
            "remaining_supply_pct",
            "recently_sold_or_transferred_pct",
        ):
            value = getattr(self, name)
            if not np.isfinite(value) or value < 0 or value > 100:
                raise ValueError(f"{name} must be in [0, 100]")
        if self.remaining_supply_pct > self.launch_supply_pct + 1e-6:
            raise ValueError("remaining bundle supply cannot exceed launch supply")
        if self.attributed_wallet_count < 0:
            raise ValueError("attributed wallet count cannot be negative")
        if not self.estimator_version:
            raise ValueError("estimator version is required")


@dataclass(frozen=True)
class FunnelSnapshot:
    activated_at_ms: int
    source: str
    market_cap_usd: float
    liquidity_usd: float
    rolling_buy_volume_5m_usd: float
    rolling_sell_volume_5m_usd: float
    buy_share_5m: float

    def validate(self) -> None:
        if self.activated_at_ms < 0 or not self.source:
            raise ValueError("valid activation timestamp and source are required")
        if self.market_cap_usd <= 0:
            raise ValueError("activation market cap must be positive")
        if not 0 <= self.buy_share_5m <= 1:
            raise ValueError("buy share must be in [0, 1]")


@dataclass(frozen=True)
class MarketFrame:
    timestamp_ms: int
    features: np.ndarray
    mark_price_usd: float
    buy_price_usd: float
    sell_price_usd: float
    token_reserve: float
    quote_reserve_usd: float
    executable_buy: bool
    executable_sell: bool
    collector_healthy: bool = True
    virtual_quote_reserve_usd: float = 0.0

    def validate(self, feature_count: int | None = None) -> None:
        if self.features.ndim != 1:
            raise ValueError("features must be a one-dimensional vector")
        if feature_count is not None and self.features.shape[0] != feature_count:
            raise ValueError("feature count does not match schema")
        if not np.all(np.isfinite(self.features)):
            raise ValueError("features contain non-finite values")
        if self.timestamp_ms < 0:
            raise ValueError("timestamp must be non-negative")
        for name in ("mark_price_usd", "buy_price_usd", "sell_price_usd"):
            value = getattr(self, name)
            if not np.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.executable_buy and self.buy_price_usd <= 0:
            raise ValueError("executable buy requires a positive buy price")
        if self.executable_sell and self.sell_price_usd <= 0:
            raise ValueError("executable sell requires a positive sell price")
        if not all(np.isfinite(value) for value in (
            self.token_reserve, self.quote_reserve_usd, self.virtual_quote_reserve_usd
        )):
            raise ValueError("non-finite pool reserves")
        if self.token_reserve < 0 or self.quote_reserve_usd < 0:
            raise ValueError("pool reserves must be non-negative")


@dataclass
class Trajectory:
    campaign_id: str
    mint: str
    source: str
    feature_schema_version: str
    feature_names: tuple[str, ...]
    timestamps_ms: np.ndarray
    features: np.ndarray
    mark_prices_usd: np.ndarray
    buy_prices_usd: np.ndarray
    sell_prices_usd: np.ndarray
    token_reserves: np.ndarray
    quote_reserves_usd: np.ndarray
    executable_buy: np.ndarray
    executable_sell: np.ndarray
    collector_healthy: np.ndarray
    activation: Mapping[str, Any] = field(default_factory=dict)
    bundle: Mapping[str, Any] = field(default_factory=dict)
    retirement_reason: str = ""
    # None is allowed only when reading obsolete shards for forensic comparison.
    # It never means that the curve is known to have zero virtual reserves.
    virtual_quote_reserves_usd: np.ndarray | None = None

    def validate(self) -> None:
        if self.feature_schema_version == "rl_features_v3_virtual_curve" and self.virtual_quote_reserves_usd is None:
            raise ValueError("v3 trajectory requires explicit virtual reserves")
        if not self.campaign_id or not self.mint:
            raise ValueError("campaign_id and mint are required")
        if self.features.ndim != 2 or self.features.shape[1] != len(self.feature_names):
            raise ValueError("feature matrix does not match feature names")
        length = self.features.shape[0]
        if length == 0:
            raise ValueError("trajectory cannot be empty")
        vectors = (
            self.timestamps_ms,
            self.mark_prices_usd,
            self.buy_prices_usd,
            self.sell_prices_usd,
            self.token_reserves,
            self.quote_reserves_usd,
            self.executable_buy,
            self.executable_sell,
            self.collector_healthy,
        )
        if any(len(vector) != length for vector in vectors):
            raise ValueError("all trajectory arrays must have equal length")
        if self.virtual_quote_reserves_usd is not None and len(self.virtual_quote_reserves_usd) != length:
            raise ValueError("virtual reserve array length mismatch")
        if np.any(np.diff(self.timestamps_ms) != 1_000):
            raise ValueError("trajectory must contain contiguous one-second frames")
        if not np.all(np.isfinite(self.features)):
            raise ValueError("trajectory contains non-finite features")
        if not np.all(self.collector_healthy):
            raise ValueError("collector outages must be repaired before training admission")
        for index in range(length):
            MarketFrame(
                int(self.timestamps_ms[index]),
                self.features[index],
                float(self.mark_prices_usd[index]),
                float(self.buy_prices_usd[index]),
                float(self.sell_prices_usd[index]),
                float(self.token_reserves[index]),
                float(self.quote_reserves_usd[index]),
                bool(self.executable_buy[index]),
                bool(self.executable_sell[index]),
                bool(self.collector_healthy[index]),
                float(self.virtual_quote_reserves_usd[index]) if self.virtual_quote_reserves_usd is not None else 0.0,
            ).validate(len(self.feature_names))
