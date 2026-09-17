from __future__ import annotations

import sqlite3
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import FeatureConfig
from .contracts import BundleEstimate, FunnelSnapshot, SwapEvent, Trajectory
from .execution import constant_product_buy_with_quote, constant_product_sell_tokens
from .features import CausalFeatureBuilder
from .trajectory import TrajectoryStore, trajectory_from_frames


def _epoch_ms(value: str) -> int:
    # Python 3.10 cannot parse the provider's nine fractional digits. Truncate
    # sub-microsecond precision instead of rounding into the next causal bucket.
    normalized = value.replace("Z", "+00:00")
    normalized = re.sub(r"(\.\d{6})\d+(?=[+-]\d{2}:\d{2}$)", r"\1", normalized)
    return int(datetime.fromisoformat(normalized).timestamp() * 1_000)


@dataclass(frozen=True)
class CampaignRow:
    campaign_id: str
    run_id: int
    mint: str
    pool: str
    source: str
    activated_at_ms: int
    retired_at_ms: int | None
    token_supply: float
    activation_price_usd: float
    activation_mcap_usd: float
    activation_liquidity_usd: float
    activation_buy_usd: float
    activation_sell_usd: float
    activation_buy_share: float
    bundle: BundleEstimate
    status: str
    retirement_reason: str
    market_state_version: str


class CollectorDatabase:
    """Read-only adapter from the Rust live collector to causal trajectories."""

    def __init__(self, path: Path) -> None:
        uri = f"file:{Path(path).resolve()}?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True)
        self.connection.row_factory = sqlite3.Row

    def campaign_ids(self, status: str = "retired") -> list[str]:
        return [row[0] for row in self.connection.execute(
            "SELECT campaign_id FROM rl_campaigns WHERE status=? ORDER BY activated_at,campaign_id",
            (status,),
        )]

    def campaign(self, campaign_id: str) -> CampaignRow:
        row = self.connection.execute(
            "SELECT c.*,COALESCE(r.market_state_version,'swap-only-v1') AS run_market_state_version "
            "FROM rl_campaigns c JOIN rl_runs r ON r.id=c.opening_run_id "
            "WHERE c.campaign_id=?", (campaign_id,)
        ).fetchone()
        if row is None:
            raise KeyError(campaign_id)
        activated = _epoch_ms(row["activated_at"])
        bundle = BundleEstimate(
            float(row["bundle_launch_supply_pct"]),
            float(row["bundle_remaining_supply_pct"]),
            float(row["bundle_recently_sold_or_transferred_pct"]),
            int(row["bundle_wallet_count"]),
            activated,
            row["bundle_estimator_version"],
        )
        bundle.validate()
        return CampaignRow(
            row["campaign_id"], int(row["opening_run_id"]), row["mint"], row["pool"],
            row["source"], activated,
            _epoch_ms(row["retired_at"]) if row["retired_at"] else None,
            float(row["token_supply"]), float(row["activation_price_usd"]),
            float(row["activation_mcap_usd"]), float(row["activation_liquidity_usd"]),
            float(row["activation_buy_volume_5m_usd"]),
            float(row["activation_sell_volume_5m_usd"]),
            float(row["activation_buy_share_5m"]), bundle, row["status"],
            row["retirement_reason"] or "", row["run_market_state_version"],
        )

    def swaps(self, campaign_id: str, start_ms: int, end_ms: int) -> list[SwapEvent]:
        start = datetime.fromtimestamp(start_ms / 1_000, timezone.utc).isoformat()
        end = datetime.fromtimestamp(end_ms / 1_000, timezone.utc).isoformat()
        rows = self.connection.execute(
            """SELECT * FROM rl_swaps WHERE campaign_id=? AND observed_at>=? AND observed_at<?
               ORDER BY observed_at,id""", (campaign_id, start, end)
        )
        return [SwapEvent(
            timestamp_ms=_epoch_ms(row["observed_at"]), signature=row["signature"],
            slot=int(row["slot"]), mint=row["mint"], pool=row["pool"], side=row["side"],
            token_amount=float(row["token_amount"]), quote_usd=float(row["quote_usd"]),
            price_usd=float(row["price_usd"]), trader=row["trader"],
            token_reserve=float(row["token_reserve"]),
            quote_reserve_usd=float(row["quote_reserve_sol"])
                * (float(row["quote_usd"]) / max(float(row["quote_sol"]), 1e-12)),
        ) for row in rows]

    def raw_swaps(self, campaign_id: str) -> list[sqlite3.Row]:
        return list(self.connection.execute(
            "SELECT * FROM rl_swaps WHERE campaign_id=? ORDER BY observed_at,id", (campaign_id,)
        ))

    def raw_pool_states(self, campaign_id: str) -> list[sqlite3.Row]:
        return list(self.connection.execute(
            "SELECT * FROM rl_pool_states WHERE campaign_id=? ORDER BY observed_at,id",
            (campaign_id,),
        ))

    def raw_swap_rows(self, campaign_id: str, start_ms: int, end_ms: int) -> list[sqlite3.Row]:
        start = datetime.fromtimestamp(start_ms / 1_000, timezone.utc).isoformat()
        end = datetime.fromtimestamp(end_ms / 1_000, timezone.utc).isoformat()
        return list(self.connection.execute(
            """SELECT * FROM rl_swaps WHERE campaign_id=? AND observed_at>=? AND observed_at<?
               ORDER BY observed_at,id""", (campaign_id, start, end)
        ))

    def bundle_snapshots(self, campaign_id: str) -> list[tuple[int, BundleEstimate]]:
        rows = self.connection.execute(
            "SELECT * FROM rl_bundle_snapshots WHERE campaign_id=? ORDER BY observed_at,id",
            (campaign_id,),
        )
        return [(_epoch_ms(row["observed_at"]), BundleEstimate(
            float(row["launch_supply_pct"]), float(row["remaining_supply_pct"]),
            float(row["sold_or_transferred_pct"]), int(row["wallet_count"]),
            _epoch_ms(row["observed_at"]), row["estimator_version"],
        )) for row in rows]

    def raw_pool_state_rows(self, campaign_id: str, start_ms: int, end_ms: int) -> list[sqlite3.Row]:
        start = datetime.fromtimestamp(start_ms / 1_000, timezone.utc).isoformat()
        end = datetime.fromtimestamp(end_ms / 1_000, timezone.utc).isoformat()
        return list(self.connection.execute(
            "SELECT * FROM rl_pool_states WHERE campaign_id=? AND observed_at>=? AND observed_at<? "
            "ORDER BY observed_at,id", (campaign_id, start, end),
        ))

    def healthy_seconds(self, run_id: int, start_second: int, end_second: int) -> set[int]:
        return {int(row[0]) for row in self.connection.execute(
            """SELECT observed_second FROM rl_heartbeats
               WHERE run_id=? AND observed_second BETWEEN ? AND ?""",
            (run_id, start_second, end_second),
        )}

    def latest_heartbeat(self, run_id: int) -> int | None:
        row = self.connection.execute(
            "SELECT MAX(observed_second) FROM rl_heartbeats WHERE run_id=?", (run_id,)
        ).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    def close(self) -> None:
        self.connection.close()


def materialize_campaign(
    database: CollectorDatabase,
    campaign_id: str,
    feature_config: FeatureConfig | None = None,
) -> Trajectory:
    config = feature_config or FeatureConfig()
    campaign = database.campaign(campaign_id)
    if campaign.status != "retired" or campaign.retired_at_ms is None:
        raise ValueError("only completely retired campaigns can be materialized")
    if campaign.market_state_version != "pool-state-v3-causal-stream":
        raise ValueError("campaign lacks verified stream timing and causal bundle availability; live admission paused")
    start = ((campaign.activated_at_ms + 999) // 1_000) * 1_000
    end = campaign.retired_at_ms // 1_000 * 1_000
    if end <= start:
        raise ValueError("campaign has no positive duration")
    activation = FunnelSnapshot(
        campaign.activated_at_ms, campaign.source, campaign.activation_mcap_usd,
        campaign.activation_liquidity_usd, campaign.activation_buy_usd,
        campaign.activation_sell_usd, campaign.activation_buy_share,
    )
    bundles = database.bundle_snapshots(campaign_id)
    if not bundles:
        raise ValueError("campaign lacks the mandatory bundle estimate")
    if bundles[0][0] > campaign.activated_at_ms:
        raise ValueError("initial bundle was unavailable at activation; delayed policy start must be explicit")
    raw_swaps = database.raw_swaps(campaign_id)
    raw_pool_states = database.raw_pool_states(campaign_id)
    swaps_by_second: dict[int, list[SwapEvent]] = {}
    swap_state: dict[int, tuple[float, float, float]] = {}
    for row in raw_swaps:
        timestamp = _epoch_ms(row["observed_at"])
        second = timestamp // 1_000 * 1_000
        sol_usd = float(row["quote_usd"]) / max(float(row["quote_sol"]), 1e-12)
        event = SwapEvent(
            timestamp, row["signature"], int(row["slot"]), row["mint"], row["pool"],
            row["side"], float(row["token_amount"]), float(row["quote_usd"]),
            float(row["price_usd"]), row["trader"], float(row["token_reserve"]),
            float(row["quote_reserve_sol"]) * sol_usd,
        )
        swaps_by_second.setdefault(second, []).append(event)
        swap_state[second] = (event.price_usd, event.token_reserve or 0.0,
                              event.quote_reserve_usd or 0.0)
    pool_state: dict[int, tuple[float, float, float]] = {}
    for row in raw_pool_states:
        timestamp = _epoch_ms(row["observed_at"])
        second = timestamp // 1_000 * 1_000
        pool_state[second] = (
            float(row["price_usd"]),
            float(row["token_reserve"]),
            max(0.0, float(row["liquidity_usd"]) / 2.0),
        )
    # Heartbeats are causal watermarks, not a required row for every wall-clock
    # second. A later heartbeat certifies that all events available before it
    # have been persisted. Skipped intermediate status writes therefore do not
    # make an otherwise uninterrupted campaign unusable.
    latest_heartbeat = database.latest_heartbeat(campaign.run_id)
    if latest_heartbeat is None or latest_heartbeat * 1_000 < end:
        raise ValueError("collector watermark does not cover campaign retirement")
    builder = CausalFeatureBuilder(activation, bundles[0][1], config)
    frames = []
    bundle_index = 0
    current_bundle = bundles[0][1]
    price = campaign.activation_price_usd
    quote_reserve = max(campaign.activation_liquidity_usd / 2.0, 0.0)
    token_reserve = quote_reserve / max(price, 1e-12)
    initial_seconds = [second for second in pool_state if second < start]
    if initial_seconds:
        price, token_reserve, quote_reserve = pool_state[max(initial_seconds)]
    else:
        initial_seconds = [second for second in swap_state if second < start]
        if initial_seconds:
            price, token_reserve, quote_reserve = swap_state[max(initial_seconds)]
    for second in range(start, end + 1_000, 1_000):
        while bundle_index + 1 < len(bundles) and bundles[bundle_index + 1][0] <= second + 999:
            bundle_index += 1
            current_bundle = bundles[bundle_index][1]
        events = swaps_by_second.get(second, [])
        if second in pool_state:
            price, token_reserve, quote_reserve = pool_state[second]
        elif second in swap_state:
            price, token_reserve, quote_reserve = swap_state[second]
        buy = constant_product_buy_with_quote(
            config.standardized_trade_usd, token_reserve, quote_reserve
        )
        sell_tokens = config.standardized_trade_usd / max(price, 1e-12)
        sell = constant_product_sell_tokens(sell_tokens, token_reserve, quote_reserve)
        frame = builder.push_second(
            second, events, market_cap_usd=price * campaign.token_supply,
            liquidity_usd=quote_reserve * 2.0, mark_price_usd=price,
            buy_price_usd=buy.average_price_usd if buy else 0.0,
            sell_price_usd=sell.average_price_usd if sell else 0.0,
            token_reserve=token_reserve, quote_reserve_usd=quote_reserve,
            executable_buy=buy is not None, executable_sell=sell is not None,
            collector_healthy=True, bundle=current_bundle,
        )
        frames.append(frame)
    return trajectory_from_frames(
        campaign.campaign_id, campaign.mint, campaign.source, config.schema_version,
        builder.names, frames, activation, campaign.bundle, campaign.retirement_reason,
    )


def materialize_all_retired(
    collector_path: Path,
    trajectory_root: Path,
) -> dict[str, str]:
    database = CollectorDatabase(collector_path)
    store = TrajectoryStore(trajectory_root)
    result: dict[str, str] = {}
    for campaign_id in database.campaign_ids("retired"):
        try:
            store.put(materialize_campaign(database, campaign_id))
            result[campaign_id] = "stored"
        except Exception as error:
            result[campaign_id] = f"rejected: {error}"
    database.close()
    return result
