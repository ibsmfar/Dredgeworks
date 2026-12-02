#!/usr/bin/env python3
"""Materialize the causal trajectory-v2 research matrix.

The existing v1 observation table supplies only the *causal observation
schedule* and verified continuous coverage bounds.  Features are rebuilt from
the normalized exact swaps under the v2 contract.  Labels are kept in a
separate matrix and use only buckets strictly after the observation epoch.

The output is a compressed NumPy archive plus an adjacent JSON manifest.  It
is deliberately a research artifact: unavailable bundle/regime inputs remain
NaN and are never substituted with present-day state.
"""

from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "tools/acquisition"))

import argparse
import bisect
import hashlib
import json
import math
import os
import sqlite3
import statistics
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from decode_enrichment_windows import DECODER_VERSION
from model_contract import (
    BARRIER_PAIRS,
    HORIZONS_SECONDS,
    MAE_THRESHOLDS,
    MFE_THRESHOLDS,
    OBSERVATION_GRID_SECONDS,
    TERMINAL_RETURN_THRESHOLDS,
    contract_fingerprint,
    expanded_feature_names,
)
from trajectory_features_v2 import (
    FEATURE_ENGINE_VERSION,
    HABar,
    RawBar,
    SwapEvent,
    _ha_bars,
    _wick_features,
)
from reference_market import CausalReferenceSeries, load_reference_series


DATASET_VERSION = "trajectory_5s_v3_aug24_usd"
TARGET_ENGINE_VERSION = "trajectory_targets_v3_usd_indexed_v1"
DEFAULT_SOURCE_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_SCHEDULE_DB = Path("data/ml_model/trajectory.sqlite")
DEFAULT_OUTPUT = Path("data/ml_model/trajectory_v3_aug24_usd.npz")
DEFAULT_SCHEDULE_VERSION = "trajectory_5s_v1"
DEFAULT_SOL_USD = Path("data/ml_model/reference/sol_usd_coinbase_2026-08-24.json")
PUMPFUN_TOKEN_SUPPLY = 1_000_000_000.0
WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112"
USD_STABLECOIN_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}


@dataclass(frozen=True)
class ScheduledRow:
    observation_epoch: int
    coverage_start_epoch: int
    coverage_end_epoch_exclusive: int


@dataclass(frozen=True)
class MintSchedule:
    mint: str
    pool: str
    migrated_epoch: int
    rows: tuple[ScheduledRow, ...]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", type=Path, default=DEFAULT_SOURCE_DB)
    parser.add_argument("--schedule-db", type=Path, default=DEFAULT_SCHEDULE_DB)
    parser.add_argument("--schedule-version", default=DEFAULT_SCHEDULE_VERSION)
    parser.add_argument("--sol-usd", type=Path, default=DEFAULT_SOL_USD)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--dataset-version",
        default=DATASET_VERSION,
        help="Version recorded in the output manifest; does not alter features.",
    )
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def _nan() -> float:
    return float("nan")


def _safe_return(current: float, prior: float | None) -> float:
    return current / prior - 1.0 if prior is not None and prior > 0 else _nan()


def _signed_log(value: float) -> float:
    return math.copysign(math.log1p(abs(value)), value)


def _quantile(values: list[float], probability: float) -> float:
    if not values:
        return _nan()
    ordered = sorted(values)
    index = max(0, math.ceil(probability * len(ordered)) - 1)
    return ordered[index]


def load_schedules(db_path: Path, dataset_version: str) -> list[MintSchedule]:
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT mint,pool,migrated_epoch,observation_epoch,
               coverage_start_epoch,coverage_end_epoch_exclusive
        FROM trajectory_observations
        WHERE dataset_version=?
        ORDER BY mint,observation_epoch
        """,
        (dataset_version,),
    ).fetchall()
    conn.close()
    if not rows:
        raise RuntimeError(f"no observation schedule rows for {dataset_version}")
    grouped: dict[str, list[ScheduledRow]] = {}
    identity: dict[str, tuple[str, int]] = {}
    for row in rows:
        mint = str(row["mint"])
        grouped.setdefault(mint, []).append(
            ScheduledRow(
                int(row["observation_epoch"]),
                int(row["coverage_start_epoch"]),
                int(row["coverage_end_epoch_exclusive"]),
            )
        )
        identity[mint] = (str(row["pool"]), int(row["migrated_epoch"]))
    return [
        MintSchedule(mint, identity[mint][0], identity[mint][1], tuple(grouped[mint]))
        for mint in sorted(grouped)
    ]


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _initial_bundle(conn: sqlite3.Connection, mint: str) -> dict[str, float]:
    missing = {
        "initial_bundled_supply_pct": _nan(),
        "initial_largest_cluster_pct": _nan(),
        "initial_cluster_wallet_count": _nan(),
        "bundle_fingerprint_confidence": _nan(),
    }
    if not _table_exists(conn, "bundle_fingerprints"):
        return missing
    row = conn.execute(
        """
        SELECT initial_bundled_supply_pct,initial_largest_cluster_pct,
               initial_cluster_wallet_count,confidence,
               bundle_sequence_complete,accounts_truncated
        FROM bundle_fingerprints WHERE mint=?
        """,
        (mint,),
    ).fetchone()
    if row is None or not int(row[4]) or int(row[5]):
        return missing
    return {
        "initial_bundled_supply_pct": float(row[0]),
        "initial_largest_cluster_pct": float(row[1]),
        "initial_cluster_wallet_count": float(row[2]),
        "bundle_fingerprint_confidence": float(row[3]),
    }


def _bundle_snapshot(
    conn: sqlite3.Connection, mint: str, observation_epoch: int
) -> dict[str, float]:
    missing = {
        "bundle_state_available": 0.0,
        "bundle_known_owner_remaining_supply_pct": _nan(),
        "bundle_known_owner_retention_pct": _nan(),
        "bundle_unattributed_outflow_supply_pct": _nan(),
        "bundle_tracked_owner_count": _nan(),
        "bundle_tracked_account_count": _nan(),
        "bundle_seconds_since_last_event": _nan(),
    }
    if not _table_exists(conn, "bundle_state_snapshots"):
        return missing
    row = conn.execute(
        """
        SELECT available,known_owner_remaining_supply_pct,
               known_owner_retention_pct,unattributed_outflow_supply_pct,
               tracked_owner_count,tracked_account_count,
               seconds_since_last_bundle_event,coverage_complete_through_epoch
        FROM bundle_state_snapshots
        WHERE mint=? AND observation_epoch=?
        ORDER BY reconstruction_version DESC LIMIT 1
        """,
        (mint, observation_epoch),
    ).fetchone()
    if row is None or not int(row[0]) or int(row[7]) < observation_epoch:
        return missing
    return {
        "bundle_state_available": 1.0,
        "bundle_known_owner_remaining_supply_pct": float(row[1]),
        "bundle_known_owner_retention_pct": float(row[2]),
        "bundle_unattributed_outflow_supply_pct": float(row[3]),
        "bundle_tracked_owner_count": float(row[4]),
        "bundle_tracked_account_count": float(row[5]),
        "bundle_seconds_since_last_event": (
            float(row[6]) if row[6] is not None else _nan()
        ),
    }


class IndexedInterval:
    """Indexed exact swaps for one continuously decoded interval."""

    def __init__(self, events: list[SwapEvent], start: int, end: int):
        self.events = sorted(events, key=lambda item: item.order_key)
        self.epochs = [event.epoch for event in self.events]
        self.start = start
        self.end = end
        self.first_price = self.events[0].price_quote if self.events else None
        self.first_buy_epoch: dict[str, int] = {}
        for event in self.events:
            if event.side == "buy" and event.trader:
                self.first_buy_epoch.setdefault(event.trader, event.epoch)
        self.raw_1m, self.ha_1m = self._bars(60)
        self.raw_5m, self.ha_5m = self._bars(300)

    def _bars(self, seconds: int) -> tuple[list[RawBar], list[HABar]]:
        grouped: dict[int, list[SwapEvent]] = {}
        for event in self.events:
            bar_start = event.epoch - event.epoch % seconds
            grouped.setdefault(bar_start, []).append(event)
        raw: list[RawBar] = []
        for bar_start, rows in sorted(grouped.items()):
            prices = [row.price_quote for row in rows]
            raw.append(
                RawBar(
                    bar_start,
                    seconds,
                    prices[0],
                    max(prices),
                    min(prices),
                    prices[-1],
                )
            )
        return raw, _ha_bars(raw)

    def hi(self, epoch: int) -> int:
        return bisect.bisect_right(self.epochs, epoch)

    def price_at(self, epoch: int) -> float | None:
        index = self.hi(epoch) - 1
        return self.events[index].price_quote if index >= 0 else None

    def rows(self, lower_exclusive: int, upper_inclusive: int) -> list[SwapEvent]:
        lo = bisect.bisect_right(self.epochs, lower_exclusive)
        hi = bisect.bisect_right(self.epochs, upper_inclusive)
        return self.events[lo:hi]

    def closes(self, observation_epoch: int, seconds: int) -> list[float]:
        start = observation_epoch - seconds
        current = self.price_at(start)
        if current is None:
            return []
        values: list[float] = []
        index = self.hi(start)
        for bucket_end in range(start + 5, observation_epoch + 1, 5):
            while index < len(self.events) and self.events[index].epoch <= bucket_end:
                current = self.events[index].price_quote
                index += 1
            values.append(current)
        return values

    @staticmethod
    def _completed_bar_features(
        raw: list[RawBar], ha: list[HABar], observation_epoch: int, prefix: str
    ) -> dict[str, float]:
        current_start = observation_epoch - observation_epoch % raw[0].seconds if raw else 0
        starts = [bar.start_epoch for bar in raw]
        index = bisect.bisect_left(starts, current_start) - 1
        if index < 0:
            if prefix == "1m":
                return {
                    "raw_1m_return": _nan(), "raw_1m_range": _nan(),
                    "raw_1m_upper_wick_ratio": _nan(),
                    "raw_1m_lower_wick_ratio": _nan(),
                    "ha_1m_direction": _nan(), "ha_1m_body_ratio": _nan(),
                    "ha_1m_upper_wick_ratio": _nan(),
                    "ha_1m_lower_wick_ratio": _nan(), "ha_1m_streak": _nan(),
                }
            return {
                "ha_5m_direction": _nan(), "ha_5m_body_ratio": _nan(),
                "ha_5m_upper_wick_ratio": _nan(),
                "ha_5m_lower_wick_ratio": _nan(), "ha_5m_streak": _nan(),
            }
        raw_bar = raw[index]
        ha_bar = ha[index]
        ha_body, ha_upper, ha_lower = _wick_features(
            ha_bar.open, ha_bar.high, ha_bar.low, ha_bar.close
        )
        direction = ha_bar.direction
        streak = 0
        if direction:
            cursor = index
            while cursor >= 0 and ha[cursor].direction == direction:
                streak += direction
                cursor -= 1
        result = {
            f"ha_{prefix}_direction": float(direction),
            f"ha_{prefix}_body_ratio": ha_body,
            f"ha_{prefix}_upper_wick_ratio": ha_upper,
            f"ha_{prefix}_lower_wick_ratio": ha_lower,
            f"ha_{prefix}_streak": float(streak),
        }
        if prefix == "1m":
            _, upper, lower = _wick_features(
                raw_bar.open, raw_bar.high, raw_bar.low, raw_bar.close
            )
            result.update({
                "raw_1m_return": _safe_return(raw_bar.close, raw_bar.open),
                "raw_1m_range": (raw_bar.high - raw_bar.low) / raw_bar.open,
                "raw_1m_upper_wick_ratio": upper,
                "raw_1m_lower_wick_ratio": lower,
            })
        return result

    def candle_features(self, observation_epoch: int) -> dict[str, float]:
        result = self._completed_bar_features(
            self.raw_1m, self.ha_1m, observation_epoch, "1m"
        )
        result.update(self._completed_bar_features(
            self.raw_5m, self.ha_5m, observation_epoch, "5m"
        ))
        for seconds, prefix in ((60, "1m"), (300, "5m")):
            bar_start = observation_epoch - observation_epoch % seconds
            rows = self.rows(bar_start - 1, observation_epoch)
            if rows:
                prices = [item.price_quote for item in rows]
                result[f"partial_{prefix}_return"] = _safe_return(prices[-1], prices[0])
                result[f"partial_{prefix}_range"] = (max(prices) - min(prices)) / prices[0]
            else:
                result[f"partial_{prefix}_return"] = _nan()
                result[f"partial_{prefix}_range"] = _nan()
            result[f"partial_{prefix}_elapsed"] = float(observation_epoch - bar_start)
        return result


def _volatility(closes: list[float]) -> float:
    if len(closes) < 2:
        return _nan()
    values = [math.log(right / left) for left, right in zip(closes, closes[1:])]
    return statistics.pstdev(values) if len(values) > 1 else abs(values[0])


def _efficiency(closes: list[float]) -> float:
    if len(closes) < 2:
        return _nan()
    path = sum(abs(right - left) for left, right in zip(closes, closes[1:]))
    return abs(closes[-1] - closes[0]) / path if path else 0.0


def build_indexed_features(
    interval: IndexedInterval,
    observation_epoch: int,
    *,
    migration_epoch: int,
    campaign_ordinal: int,
    prior_campaign_end: int | None,
    graduation_price: float | None,
    known_lifetime_high: float,
    initial_bundle: dict[str, float],
    bundle_snapshot: dict[str, float],
    total_supply: float = PUMPFUN_TOKEN_SUPPLY,
    regime_features: dict[str, float] | None = None,
) -> dict[str, float]:
    hi = interval.hi(observation_epoch)
    if hi <= 0:
        raise ValueError("no causal swap at observation")
    causal = interval.events[:hi]
    current = causal[-1].price_quote
    campaign_high = max(item.price_quote for item in causal)
    result: dict[str, float] = {
        "log_market_cap_usd": math.log(current * total_supply),
        "log_seconds_since_last_swap": math.log1p(observation_epoch - causal[-1].epoch),
        "log_campaign_age": math.log1p(observation_epoch - interval.start),
        "log_liquidity": next(
            (math.log(item.liquidity_quote) for item in reversed(causal) if item.liquidity_quote),
            _nan(),
        ),
        "seconds_since_graduation": float(observation_epoch - migration_epoch),
        "seconds_since_prior_campaign": (
            float(interval.start - prior_campaign_end)
            if prior_campaign_end is not None else _nan()
        ),
        "prior_campaign_count": float(campaign_ordinal),
        "return_since_graduation": _safe_return(current, graduation_price),
        "return_since_campaign_start": _safe_return(current, interval.first_price),
        "drawdown_from_campaign_high": current / campaign_high - 1.0,
        "drawdown_from_known_lifetime_high": current / known_lifetime_high - 1.0,
    }
    for seconds in (5, 15, 30, 60, 120, 300):
        result[f"return_{seconds}s"] = _safe_return(
            current, interval.price_at(observation_epoch - seconds)
        )
    for seconds in (30, 60, 300):
        rows = interval.rows(observation_epoch - seconds, observation_epoch)
        prices = [item.price_quote for item in rows]
        closes = interval.closes(observation_epoch, seconds)
        result[f"realized_volatility_{seconds}s"] = _volatility(closes)
        result[f"high_low_range_{seconds}s"] = (
            max(prices) / min(prices) - 1.0 if prices else _nan()
        )
        result[f"directional_efficiency_{seconds}s"] = _efficiency(closes)
    for seconds in (60, 300):
        rows = interval.rows(observation_epoch - seconds, observation_epoch)
        rolling_high = max((item.price_quote for item in rows), default=current)
        result[f"drawdown_from_rolling_high_{seconds}s"] = current / rolling_high - 1.0
    for seconds in (15, 60):
        recent = _safe_return(current, interval.price_at(observation_epoch - seconds))
        prior_end = interval.price_at(observation_epoch - seconds)
        prior_start = interval.price_at(observation_epoch - 2 * seconds)
        prior = _safe_return(prior_end, prior_start) if prior_end else _nan()
        result[f"price_acceleration_{seconds}s"] = recent - prior
    latest_high_epoch = max(
        item.epoch for item in causal if item.price_quote == campaign_high
    )
    result["seconds_since_new_high"] = float(observation_epoch - latest_high_epoch)

    for seconds in (5, 15, 30, 60, 300):
        rows = interval.rows(observation_epoch - seconds, observation_epoch)
        buys = [item for item in rows if item.side == "buy"]
        sells = [item for item in rows if item.side == "sell"]
        buy_quote = sum(item.quote_amount for item in buys)
        sell_quote = sum(item.quote_amount for item in sells)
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
            buyer_set = {item.trader for item in buys if item.trader}
            seller_set = {item.trader for item in sells if item.trader}
            result[f"unique_buyers_{seconds}s"] = float(len(buyer_set))
            result[f"unique_sellers_{seconds}s"] = float(len(seller_set))
            result[f"net_buyer_count_{seconds}s"] = float(len(buyer_set) - len(seller_set))
            boundary = observation_epoch - seconds
            new_buyers = {
                wallet for wallet in buyer_set
                if interval.first_buy_epoch.get(wallet, observation_epoch + 1) > boundary
            }
            result[f"new_buyer_share_{seconds}s"] = (
                len(new_buyers) / len(buyer_set) if buyer_set else 0.0
            )
            result[f"repeat_buyer_share_{seconds}s"] = (
                1.0 - result[f"new_buyer_share_{seconds}s"] if buyer_set else 0.0
            )
            sizes = [item.quote_amount for item in rows]
            result[f"median_trade_quote_{seconds}s"] = statistics.median(sizes) if sizes else 0.0
            result[f"p90_trade_quote_{seconds}s"] = _quantile(sizes, 0.90) if sizes else 0.0
            by_wallet: dict[str, float] = {}
            for item in rows:
                if item.trader:
                    by_wallet[item.trader] = by_wallet.get(item.trader, 0.0) + item.quote_amount
            ranked = sorted(by_wallet.values(), reverse=True)
            result[f"top_wallet_volume_share_{seconds}s"] = (
                ranked[0] / gross if ranked and gross else 0.0
            )
            result[f"top5_wallet_volume_share_{seconds}s"] = (
                sum(ranked[:5]) / gross if gross else 0.0
            )

    for seconds in (15, 60):
        recent = interval.rows(observation_epoch - seconds, observation_epoch)
        prior = interval.rows(observation_epoch - 2 * seconds, observation_epoch - seconds)
        volumes: dict[str, tuple[float, float]] = {}
        for side in ("buy", "sell"):
            recent_volume = sum(item.quote_amount for item in recent if item.side == side)
            prior_volume = sum(item.quote_amount for item in prior if item.side == side)
            result[f"{side}_volume_acceleration_{seconds}s"] = math.log(
                (recent_volume + 1e-9) / (prior_volume + 1e-9)
            )
            volumes[side] = (recent_volume, prior_volume)
        buy_quote = volumes["buy"][0]
        sell_quote = volumes["sell"][0]
        gross = buy_quote + sell_quote
        net = buy_quote - sell_quote
        displacement = result[f"return_{seconds}s"]
        result[f"price_response_per_net_flow_{seconds}s"] = (
            displacement / abs(net) if net and math.isfinite(displacement) else 0.0
        )
        result[f"price_response_per_gross_flow_{seconds}s"] = (
            displacement / gross if gross and math.isfinite(displacement) else 0.0
        )
        result[f"net_flow_over_liquidity_{seconds}s"] = _nan()
        result[f"turnover_over_liquidity_{seconds}s"] = _nan()
    result["net_flow_over_liquidity_300s"] = _nan()
    result["turnover_over_liquidity_300s"] = _nan()
    result.update(interval.candle_features(observation_epoch))
    result.update(initial_bundle)
    result.update(bundle_snapshot)
    for name in (
        "graduate_aggregate_buy_quote_300s", "graduate_aggregate_buy_quote_3600s",
        "active_graduate_count_300s", "active_graduate_count_3600s",
        "top5_activity_concentration_300s", "top5_activity_concentration_3600s",
        "cross_section_positive_share_300s", "cross_section_return_p50_300s",
        "cross_section_return_p90_300s", "sol_return_300s", "sol_return_3600s",
        "sol_realized_volatility_300s", "sol_realized_volatility_3600s",
        "btc_return_3600s", "btc_realized_volatility_3600s",
        "graduation_count_300s", "graduation_count_3600s",
    ):
        result[name] = (
            float(regime_features[name])
            if regime_features is not None and name in regime_features
            else _nan()
        )
    hour = datetime.fromtimestamp(observation_epoch, timezone.utc).hour
    angle = 2.0 * math.pi * hour / 24.0
    result["hour_sin"] = math.sin(angle)
    result["hour_cos"] = math.cos(angle)
    return result


def target_names() -> tuple[str, ...]:
    names: list[str] = []
    for horizon in HORIZONS_SECONDS:
        names.extend((
            f"terminal_return_{horizon}s", f"mfe_{horizon}s", f"mae_{horizon}s"
        ))
        names.extend(
            f"terminal_above_{_threshold_name(value)}_{horizon}s"
            for value in TERMINAL_RETURN_THRESHOLDS if value >= 0
        )
        names.extend(
            f"terminal_below_{_threshold_name(value)}_{horizon}s"
            for value in TERMINAL_RETURN_THRESHOLDS if value < 0
        )
        names.extend(f"mfe_{_threshold_name(value)}_{horizon}s" for value in MFE_THRESHOLDS)
        names.extend(f"mae_{_threshold_name(value)}_{horizon}s" for value in MAE_THRESHOLDS)
        names.extend(f"barrier_{pair.name}_{horizon}s" for pair in BARRIER_PAIRS)
    return tuple(names)


def _threshold_name(value: float) -> str:
    return ("p" if value >= 0 else "m") + str(int(round(abs(value) * 100)))


def build_targets(
    interval: IndexedInterval, observation_epoch: int, current: float
) -> dict[str, float]:
    result: dict[str, float] = {}
    for horizon in HORIZONS_SECONDS:
        buckets: list[tuple[float, float, float]] = []
        carried = current
        for end_epoch in range(
            observation_epoch + OBSERVATION_GRID_SECONDS,
            observation_epoch + horizon + 1,
            OBSERVATION_GRID_SECONDS,
        ):
            rows = interval.rows(end_epoch - OBSERVATION_GRID_SECONDS, end_epoch)
            if rows:
                prices = [item.price_quote for item in rows]
                carried = prices[-1]
                buckets.append((max(prices), min(prices), carried))
            else:
                buckets.append((carried, carried, carried))
        terminal = buckets[-1][2] / current - 1.0
        mfe = max(item[0] for item in buckets) / current - 1.0
        mae = min(item[1] for item in buckets) / current - 1.0
        result[f"terminal_return_{horizon}s"] = terminal
        result[f"mfe_{horizon}s"] = mfe
        result[f"mae_{horizon}s"] = mae
        for value in TERMINAL_RETURN_THRESHOLDS:
            key = _threshold_name(value)
            if value >= 0:
                result[f"terminal_above_{key}_{horizon}s"] = float(terminal >= value)
            else:
                result[f"terminal_below_{key}_{horizon}s"] = float(terminal <= value)
        for value in MFE_THRESHOLDS:
            result[f"mfe_{_threshold_name(value)}_{horizon}s"] = float(mfe >= value)
        for value in MAE_THRESHOLDS:
            result[f"mae_{_threshold_name(value)}_{horizon}s"] = float(mae <= value)
        for pair in BARRIER_PAIRS:
            code = 0
            for high, low, _ in buckets:
                up = high / current - 1.0 >= pair.upside
                down = low / current - 1.0 <= pair.downside
                if up and down:
                    code = 3
                    break
                if up:
                    code = 1
                    break
                if down:
                    code = 2
                    break
            result[f"barrier_{pair.name}_{horizon}s"] = float(code)
    return result


def _load_events(
    conn: sqlite3.Connection,
    mint: str,
    lower: int,
    upper: int,
    reference: CausalReferenceSeries,
) -> list[SwapEvent]:
    rows = conn.execute(
        """
        SELECT x.block_time,x.slot,t.transaction_index,x.signature,x.side,
               x.quote_amount,x.execution_price_quote,x.pool_price_quote,x.trader,
               x.quote_mint
        FROM exact_swaps x
        JOIN exact_transactions t ON t.signature=x.signature
        WHERE x.mint=? AND x.decoder_version=?
          AND x.block_time>=? AND x.block_time<?
        ORDER BY x.block_time,x.slot,t.transaction_index,x.signature
        """,
        (mint, DECODER_VERSION, lower, upper),
    ).fetchall()
    result: list[SwapEvent] = []
    for row in rows:
        quote_mint = str(row[9])
        if quote_mint == WRAPPED_SOL_MINT:
            quote_usd = reference.at_or_before(int(row[0]))
        elif quote_mint in USD_STABLECOIN_MINTS:
            quote_usd = 1.0
        else:
            raise RuntimeError(
                f"unsupported quote mint for USD normalization: {mint} {row[9]}"
            )
        price = float(row[7] or row[6]) * quote_usd
        if price <= 0:
            continue
        result.append(SwapEvent(
            epoch=int(row[0]), slot=int(row[1]), transaction_index=int(row[2]),
            signature=str(row[3]), side=str(row[4]),
            quote_amount=max(0.0, float(row[5])) * quote_usd, price_quote=price,
            trader=str(row[8]) if row[8] else None,
        ))
    return result


def process_mint_events(
    context_db: str,
    schedule: MintSchedule,
    reference_path: str,
    all_events: list[SwapEvent],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Materialize one mint from already decoded, USD-normalized events.

    Keeping this computation independent of transaction storage lets the
    historical archive path stream-decode directly into model shards while the
    SQLite reference path remains available for parity tests.
    """
    feature_names = expanded_feature_names()
    targets = target_names()
    conn = sqlite3.connect(f"file:{Path(context_db).resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    reference = load_reference_series(reference_path)
    all_events = sorted(all_events, key=lambda item: item.order_key)
    if not all_events:
        conn.close()
        return (
            np.empty((0, len(feature_names)), np.float32),
            np.empty((0, len(targets)), np.float32),
            np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0, np.int16),
        )
    initial_bundle = _initial_bundle(conn, schedule.mint)
    all_event_epochs = [item.epoch for item in all_events]
    lifetime_high_prefix: list[float] = []
    running_high = 0.0
    for item in all_events:
        running_high = max(running_high, item.price_quote)
        lifetime_high_prefix.append(running_high)
    intervals = sorted({
        (row.coverage_start_epoch, row.coverage_end_epoch_exclusive)
        for row in schedule.rows
    })
    rows_by_interval: dict[tuple[int, int], list[ScheduledRow]] = {}
    for row in schedule.rows:
        rows_by_interval.setdefault(
            (row.coverage_start_epoch, row.coverage_end_epoch_exclusive), []
        ).append(row)
    features_out: list[list[float]] = []
    targets_out: list[list[float]] = []
    epochs_out: list[int] = []
    campaign_starts: list[int] = []
    ordinals: list[int] = []
    graduation_price = all_events[0].price_quote
    previous_end: int | None = None
    for ordinal, (start, end) in enumerate(intervals):
        events = [item for item in all_events if start <= item.epoch < end]
        if not events:
            previous_end = end
            continue
        interval = IndexedInterval(events, start, end)
        for scheduled in sorted(rows_by_interval[(start, end)], key=lambda item: item.observation_epoch):
            observation_epoch = scheduled.observation_epoch
            current = interval.price_at(observation_epoch)
            if current is None or observation_epoch + max(HORIZONS_SECONDS) >= end:
                continue
            lifetime_index = bisect.bisect_right(all_event_epochs, observation_epoch) - 1
            if lifetime_index < 0:
                continue
            known_lifetime_high = lifetime_high_prefix[lifetime_index]
            regime_features = {
                "sol_return_300s": reference.return_over(observation_epoch, 300),
                "sol_return_3600s": reference.return_over(observation_epoch, 3600),
                "sol_realized_volatility_300s": reference.realized_volatility(
                    observation_epoch, 300
                ),
                "sol_realized_volatility_3600s": reference.realized_volatility(
                    observation_epoch, 3600
                ),
            }
            feature_values = build_indexed_features(
                interval,
                observation_epoch,
                migration_epoch=schedule.migrated_epoch,
                campaign_ordinal=ordinal,
                prior_campaign_end=previous_end,
                graduation_price=graduation_price,
                known_lifetime_high=known_lifetime_high,
                initial_bundle=initial_bundle,
                bundle_snapshot=_bundle_snapshot(conn, schedule.mint, observation_epoch),
                regime_features=regime_features,
            )
            if set(feature_values) != set(feature_names):
                missing = sorted(set(feature_names) - set(feature_values))
                extra = sorted(set(feature_values) - set(feature_names))
                raise RuntimeError(f"feature contract mismatch missing={missing} extra={extra}")
            target_values = build_targets(interval, observation_epoch, current)
            features_out.append([feature_values[name] for name in feature_names])
            targets_out.append([target_values[name] for name in targets])
            epochs_out.append(observation_epoch)
            campaign_starts.append(start)
            ordinals.append(ordinal)
        previous_end = end
    conn.close()
    return (
        np.asarray(features_out, dtype=np.float32),
        np.asarray(targets_out, dtype=np.float32),
        np.asarray(epochs_out, dtype=np.int64),
        np.asarray(campaign_starts, dtype=np.int64),
        np.asarray(ordinals, dtype=np.int16),
    )


def process_mint(
    source_db: str,
    schedule: MintSchedule,
    reference_path: str,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """SQLite-backed reference adapter for ``process_mint_events``."""
    conn = sqlite3.connect(f"file:{Path(source_db).resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    lower = min(row.coverage_start_epoch for row in schedule.rows)
    upper = max(row.coverage_end_epoch_exclusive for row in schedule.rows)
    reference = load_reference_series(reference_path)
    all_events = _load_events(conn, schedule.mint, lower, upper, reference)
    conn.close()
    return process_mint_events(source_db, schedule, reference_path, all_events)


def _atomic_savez(path: Path, **arrays: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    os.close(handle)
    temporary_path = Path(temporary)
    try:
        with temporary_path.open("wb") as output:
            np.savez_compressed(output, **arrays)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def main() -> int:
    args = parse_args()
    if not 1 <= args.workers <= 16:
        raise SystemExit("--workers must be between 1 and 16")
    if args.output.exists() and not args.replace:
        raise RuntimeError(f"output exists: {args.output}; use --replace")
    schedules = load_schedules(args.schedule_db, args.schedule_version)
    reference = load_reference_series(str(args.sol_usd.resolve()))
    minimum_required = min(row.observation_epoch for item in schedules for row in item.rows) - 3600
    maximum_required = max(row.coverage_end_epoch_exclusive for item in schedules for row in item.rows)
    reference.at_or_before(minimum_required)
    reference.at_or_before(maximum_required)
    feature_names = expanded_feature_names()
    targets = target_names()
    matrices: list[np.ndarray] = []
    label_matrices: list[np.ndarray] = []
    observation_epochs: list[np.ndarray] = []
    campaign_starts: list[np.ndarray] = []
    campaign_ordinals: list[np.ndarray] = []
    mint_codes: list[np.ndarray] = []
    completed = 0
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                process_mint,
                str(args.source_db),
                schedule,
                str(args.sol_usd.resolve()),
            ): index
            for index, schedule in enumerate(schedules)
        }
        for future in as_completed(futures):
            index = futures[future]
            matrix, labels, epochs, starts, ordinals = future.result()
            if len(epochs):
                matrices.append(matrix)
                label_matrices.append(labels)
                observation_epochs.append(epochs)
                campaign_starts.append(starts)
                campaign_ordinals.append(ordinals)
                mint_codes.append(np.full(len(epochs), index, dtype=np.int32))
            completed += 1
            if completed % 50 == 0 or completed == len(schedules):
                print(json.dumps({
                    "mints_complete": completed,
                    "mints_total": len(schedules),
                    "rows": int(sum(len(item) for item in observation_epochs)),
                }), flush=True)
    x = np.concatenate(matrices) if matrices else np.empty((0, len(feature_names)), np.float32)
    y = np.concatenate(label_matrices) if label_matrices else np.empty((0, len(targets)), np.float32)
    epochs = np.concatenate(observation_epochs) if observation_epochs else np.empty(0, np.int64)
    starts = np.concatenate(campaign_starts) if campaign_starts else np.empty(0, np.int64)
    ordinals = np.concatenate(campaign_ordinals) if campaign_ordinals else np.empty(0, np.int16)
    codes = np.concatenate(mint_codes) if mint_codes else np.empty(0, np.int32)
    order = np.lexsort((codes, epochs))
    x, y, epochs, starts, ordinals, codes = (
        item[order] for item in (x, y, epochs, starts, ordinals, codes)
    )
    if not len(epochs):
        raise RuntimeError("materializer produced zero rows")
    _atomic_savez(
        args.output,
        features=x,
        targets=y,
        observation_epoch=epochs,
        campaign_start_epoch=starts,
        campaign_ordinal=ordinals,
        mint_code=codes,
    )
    manifest = {
        "dataset_version": args.dataset_version,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_db": str(args.source_db.resolve()),
        "schedule_db": str(args.schedule_db.resolve()),
        "schedule_version": args.schedule_version,
        "decoder_version": DECODER_VERSION,
        "feature_engine_version": FEATURE_ENGINE_VERSION,
        "target_engine_version": TARGET_ENGINE_VERSION,
        "reference_market": {
            "path": str(args.sol_usd.resolve()),
            "sha256": hashlib.sha256(args.sol_usd.read_bytes()).hexdigest(),
            "join": "latest completed 60-second SOL-USD candle known at event/observation time",
        },
        "currency": "USD",
        "market_cap": {
            "formula": "causal token USD price multiplied by 1,000,000,000 tokens",
            "supply_assumption": PUMPFUN_TOKEN_SUPPLY,
        },
        "contract_fingerprint": contract_fingerprint(),
        "feature_names": list(feature_names),
        "target_names": list(targets),
        "mints": [schedule.mint for schedule in schedules],
        "rows": int(len(epochs)),
        "feature_count": len(feature_names),
        "target_count": len(targets),
        "causal_contract": (
            "features use only exact swaps at or before observation_epoch; labels use "
            "only future five-second buckets inside verified continuous coverage"
        ),
        "known_missing_families": {
            "bundle": "NaN unless a causally complete historical backfill exists",
            "regime": "NaN in this one-day baseline; causal market-wide materializer pending",
            "liquidity": (
                "explicit reserve liquidity remains NaN; observed price-response-per-flow "
                "features provide a causal economic depth footprint without fabrication"
            ),
        },
        "research_status": "causal_research_dataset_not_evidence_of_edge",
    }
    digest = hashlib.sha256(args.output.read_bytes()).hexdigest()
    manifest["artifact_sha256"] = digest
    manifest_path = args.output.with_suffix(".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "status": "complete", "output": str(args.output), "manifest": str(manifest_path),
        "sha256": digest, "rows": len(epochs), "features": len(feature_names),
        "targets": len(targets), "mints": len(schedules),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
