from __future__ import annotations

from dataclasses import asdict

import numpy as np

from .config import FeatureConfig
from .contracts import BundleEstimate, FunnelSnapshot, Trajectory
from .features import feature_names


def synthetic_trajectory(
    campaign_id: str,
    *,
    seconds: int = 900,
    pattern: str = "runner",
    start_ms: int = 1_800_000_000_000,
) -> Trajectory:
    config = FeatureConfig()
    names = feature_names(config)
    time = np.arange(seconds, dtype=np.float64)
    if pattern == "runner":
        price = np.exp(np.log(1.0) + time / max(seconds - 1, 1) * np.log(4.0))
    elif pattern == "rug":
        price = np.maximum(0.01, 1.0 - 0.99 * (time / max(seconds - 1, 1)) ** 2)
    elif pattern == "chop":
        price = 1.0 + 0.15 * np.sin(time / 13.0)
    else:
        raise ValueError("unknown synthetic pattern")
    timestamps = start_ms + np.arange(seconds, dtype=np.int64) * 1_000
    features = np.zeros((seconds, len(names)), dtype=np.float32)
    features[:, names.index("log_price_usd")] = np.log1p(price)
    features[:, names.index("return_1s")] = np.r_[0.0, price[1:] / price[:-1] - 1.0]
    features[:, names.index("return_from_activation")] = price / price[0] - 1.0
    features[:, names.index("log_market_cap_usd")] = np.log1p(price * 150_000)
    features[:, names.index("current_to_activation_mcap_ratio")] = price / price[0]
    activation = FunnelSnapshot(
        activated_at_ms=int(timestamps[0]),
        source="synthetic",
        market_cap_usd=150_000.0,
        liquidity_usd=50_000.0,
        rolling_buy_volume_5m_usd=15_000.0,
        rolling_sell_volume_5m_usd=8_000.0,
        buy_share_5m=15 / 23,
    )
    bundle = BundleEstimate(10.0, 4.0, 0.0, 4, int(timestamps[0]), "synthetic-v1")
    trajectory = Trajectory(
        campaign_id=campaign_id,
        mint=f"mint-{campaign_id}",
        source="synthetic",
        feature_schema_version=config.schema_version,
        feature_names=names,
        timestamps_ms=timestamps,
        features=features,
        mark_prices_usd=price,
        buy_prices_usd=price,
        sell_prices_usd=price,
        token_reserves=50_000 / price,
        quote_reserves_usd=np.full(seconds, 50_000.0),
        executable_buy=np.ones(seconds, dtype=np.bool_),
        executable_sell=np.ones(seconds, dtype=np.bool_),
        collector_healthy=np.ones(seconds, dtype=np.bool_),
        activation=asdict(activation),
        bundle=asdict(bundle),
        retirement_reason="synthetic_end",
        virtual_quote_reserves_usd=np.zeros(seconds, dtype=np.float64),
    )
    trajectory.validate()
    return trajectory
