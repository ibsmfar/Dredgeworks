#!/usr/bin/env python3
"""Build causal five-second trajectory observations from exact decoded swaps.

Every feature uses data at or before ``observation_epoch``.  Future columns are
stored as explicit labels and are never included in the model feature list.
Rows are emitted only where the complete future horizon remains inside one
continuously decoded enrichment interval.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from backfill_daily import day_window, descending_dates
from decode_enrichment_windows import DECODER_VERSION


DEFAULT_SOURCE_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_OUTPUT_DB = Path("data/ml_model/trajectory.sqlite")
DATASET_VERSION = "trajectory_5s_v1"
GRID_SECONDS = 5
FUTURE_SECONDS = 300
FEATURE_COLUMNS = [
    "log_price_quote",
    "return_15s",
    "return_30s",
    "return_60s",
    "return_300s",
    "drawdown_from_high_300s",
    "log_buy_quote_15s",
    "log_sell_quote_15s",
    "buy_share_15s",
    "log_buy_quote_60s",
    "log_sell_quote_60s",
    "buy_share_60s",
    "log_buy_quote_300s",
    "log_sell_quote_300s",
    "buy_share_300s",
    "signed_log_net_quote_15s",
    "signed_log_net_quote_60s",
    "log_tx_count_15s",
    "log_tx_count_60s",
    "log_tx_count_300s",
    "log_unique_buyers_60s",
    "log_unique_sellers_60s",
    "log_buy_acceleration_15s",
    "log_seconds_since_last_swap",
    "log_campaign_age_seconds",
]

# Kept beside the calculations so the model card can expose what every input
# actually means.  These descriptions are part of the dataset contract.
FEATURE_DESCRIPTIONS = {
    "log_price_quote": "Natural log of the latest pool quote price known at t.",
    "return_15s": "Price return from t-15s through t.",
    "return_30s": "Price return from t-30s through t.",
    "return_60s": "Price return from t-60s through t.",
    "return_300s": "Price return from t-300s through t.",
    "drawdown_from_high_300s": "Current price divided by the highest observed price in the prior 300s, minus one.",
    "log_buy_quote_15s": "log(1 + exact buy quote volume during the prior 15s).",
    "log_sell_quote_15s": "log(1 + exact sell quote volume during the prior 15s).",
    "buy_share_15s": "Buy quote volume divided by total quote volume during the prior 15s.",
    "log_buy_quote_60s": "log(1 + exact buy quote volume during the prior 60s).",
    "log_sell_quote_60s": "log(1 + exact sell quote volume during the prior 60s).",
    "buy_share_60s": "Buy quote volume divided by total quote volume during the prior 60s.",
    "log_buy_quote_300s": "log(1 + exact buy quote volume during the prior 300s).",
    "log_sell_quote_300s": "log(1 + exact sell quote volume during the prior 300s).",
    "buy_share_300s": "Buy quote volume divided by total quote volume during the prior 300s.",
    "signed_log_net_quote_15s": "Signed log of buy quote volume minus sell quote volume over 15s.",
    "signed_log_net_quote_60s": "Signed log of buy quote volume minus sell quote volume over 60s.",
    "log_tx_count_15s": "log(1 + exact swap count during the prior 15s).",
    "log_tx_count_60s": "log(1 + exact swap count during the prior 60s).",
    "log_tx_count_300s": "log(1 + exact swap count during the prior 300s).",
    "log_unique_buyers_60s": "log(1 + distinct buying wallets during the prior 60s).",
    "log_unique_sellers_60s": "log(1 + distinct selling wallets during the prior 60s).",
    "log_buy_acceleration_15s": "Log ratio of buy volume in the latest 15s to the preceding 15s.",
    "log_seconds_since_last_swap": "log(1 + seconds since the latest exact swap at t).",
    "log_campaign_age_seconds": "log(1 + seconds since this continuous decoded interval began).",
}


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS dataset_metadata (
    dataset_version TEXT PRIMARY KEY,
    policy_version TEXT NOT NULL,
    grid_seconds INTEGER NOT NULL,
    future_seconds INTEGER NOT NULL,
    feature_columns_json TEXT NOT NULL,
    source_db TEXT NOT NULL,
    start_date TEXT NOT NULL,
    days INTEGER NOT NULL,
    timezone TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    causal_contract TEXT NOT NULL,
    source_quality_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trajectory_observations (
    dataset_version TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    mint TEXT NOT NULL,
    pool TEXT NOT NULL,
    migrated_epoch INTEGER NOT NULL,
    observation_epoch INTEGER NOT NULL,
    coverage_start_epoch INTEGER NOT NULL,
    coverage_end_epoch_exclusive INTEGER NOT NULL,
    log_price_quote REAL NOT NULL,
    return_15s REAL NOT NULL,
    return_30s REAL NOT NULL,
    return_60s REAL NOT NULL,
    return_300s REAL NOT NULL,
    drawdown_from_high_300s REAL NOT NULL,
    log_buy_quote_15s REAL NOT NULL,
    log_sell_quote_15s REAL NOT NULL,
    buy_share_15s REAL NOT NULL,
    log_buy_quote_60s REAL NOT NULL,
    log_sell_quote_60s REAL NOT NULL,
    buy_share_60s REAL NOT NULL,
    log_buy_quote_300s REAL NOT NULL,
    log_sell_quote_300s REAL NOT NULL,
    buy_share_300s REAL NOT NULL,
    signed_log_net_quote_15s REAL NOT NULL,
    signed_log_net_quote_60s REAL NOT NULL,
    log_tx_count_15s REAL NOT NULL,
    log_tx_count_60s REAL NOT NULL,
    log_tx_count_300s REAL NOT NULL,
    log_unique_buyers_60s REAL NOT NULL,
    log_unique_sellers_60s REAL NOT NULL,
    log_buy_acceleration_15s REAL NOT NULL,
    log_seconds_since_last_swap REAL NOT NULL,
    log_campaign_age_seconds REAL NOT NULL,
    future_return_60s REAL NOT NULL,
    future_return_300s REAL NOT NULL,
    future_mfe_60s REAL NOT NULL,
    future_mae_60s REAL NOT NULL,
    future_mfe_300s REAL NOT NULL,
    future_mae_300s REAL NOT NULL,
    up50_before_down20_300s INTEGER NOT NULL,
    down20_before_up50_300s INTEGER NOT NULL,
    barrier_outcome_300s TEXT NOT NULL,
    PRIMARY KEY (dataset_version,mint,observation_epoch)
);

CREATE INDEX IF NOT EXISTS trajectory_observations_time_idx
    ON trajectory_observations(dataset_version,observation_epoch);
CREATE INDEX IF NOT EXISTS trajectory_observations_migration_idx
    ON trajectory_observations(dataset_version,migrated_epoch,mint);
"""


@dataclass(frozen=True)
class MintWork:
    mint: str
    pool: str
    migrated_epoch: int
    intervals: tuple[tuple[int, int, int], ...]  # coverage start/end, eligible start


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", type=Path, default=DEFAULT_SOURCE_DB)
    parser.add_argument("--output-db", type=Path, default=DEFAULT_OUTPUT_DB)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def signed_log(value: float) -> float:
    return math.copysign(math.log1p(abs(value)), value)


def safe_return(current: float, previous: float) -> float:
    return current / previous - 1.0 if current > 0 and previous > 0 else 0.0


def merge_intervals(rows: Iterable[sqlite3.Row]) -> tuple[tuple[int, int, int], ...]:
    merged: list[list[int]] = []
    for row in rows:
        start = int(row["start_epoch"])
        end = int(row["end_epoch_exclusive"])
        eligible = int(row["decision_eligible_epoch"])
        if not merged or start > merged[-1][1]:
            merged.append([start, end, eligible])
        else:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2] = min(merged[-1][2], eligible)
    return tuple((start, end, eligible) for start, end, eligible in merged)


def load_work(
    db_path: Path,
    policy: str,
    lower: int,
    upper: int,
) -> list[MintWork]:
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT g.mint,g.pool,g.migrated_epoch,w.start_epoch,w.end_epoch_exclusive,
               w.decision_eligible_epoch
        FROM graduated_mints g
        JOIN enrichment_windows w ON w.mint=g.mint
        JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.policy_version=? AND s.status='complete'
          AND g.migrated_epoch>=? AND g.migrated_epoch<?
        ORDER BY g.mint,w.start_epoch,w.end_epoch_exclusive
        """,
        (policy, lower, upper),
    ).fetchall()
    conn.close()
    grouped: dict[str, list[sqlite3.Row]] = defaultdict(list)
    identity: dict[str, tuple[str, int]] = {}
    for row in rows:
        grouped[str(row["mint"])].append(row)
        identity[str(row["mint"])] = (str(row["pool"]), int(row["migrated_epoch"]))
    return [
        MintWork(mint, identity[mint][0], identity[mint][1], merge_intervals(grouped[mint]))
        for mint in sorted(grouped)
    ]


def load_source_quality(
    db_path: Path, policy: str, lower: int, upper: int
) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    rows = conn.execute(
        """
        SELECT COALESCE(a.status,'missing_audit') AS status,
               COALESCE(a.reason,'missing_audit') AS reason,
               COUNT(*) AS memberships
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        JOIN enrichment_window_scans s ON s.window_id=w.id AND s.status='complete'
        JOIN enrichment_window_transactions m ON m.window_id=w.id
        LEFT JOIN exact_transaction_decode_audits a
          ON a.signature=m.signature AND a.mint=w.mint AND a.decoder_version=?
        WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
        GROUP BY COALESCE(a.status,'missing_audit'),COALESCE(a.reason,'missing_audit')
        """,
        (DECODER_VERSION, policy, lower, upper),
    ).fetchall()
    conn.close()
    by_status: dict[str, int] = defaultdict(int)
    by_reason: dict[str, int] = {}
    for status, reason, count in rows:
        by_status[str(status)] += int(count)
        by_reason[str(reason)] = int(count)
    total = sum(by_status.values())
    unsupported = by_status.get("unsupported", 0)
    return {
        "unit": "window transaction memberships; overlap may repeat a signature",
        "decoder_version": DECODER_VERSION,
        "memberships": total,
        "by_status": dict(by_status),
        "by_reason": by_reason,
        "unsupported_rate": unsupported / total if total else None,
        "warning": (
            "Unsupported rows remain available in the immutable raw archive but do not "
            "contribute normalized swap features."
        ),
    }


def prefix(values: list[float]) -> list[float]:
    result = [0.0]
    total = 0.0
    for value in values:
        total += value
        result.append(total)
    return result


def range_sum(values: list[float], index: int, buckets: int) -> float:
    return values[index + 1] - values[max(0, index + 1 - buckets)]


def barrier_outcome(
    current: float,
    highs: list[float],
    lows: list[float],
    start: int,
    end: int,
) -> tuple[int, int, str]:
    up_at: int | None = None
    down_at: int | None = None
    for index in range(start, end):
        if up_at is None and highs[index] / current - 1.0 >= 0.50:
            up_at = index
        if down_at is None and lows[index] / current - 1.0 <= -0.20:
            down_at = index
        if up_at is not None or down_at is not None:
            if up_at == down_at:
                return 0, 0, "ambiguous_same_bucket"
            if up_at is not None and (down_at is None or up_at < down_at):
                return 1, 0, "up50_first"
            if down_at is not None and (up_at is None or down_at < up_at):
                return 0, 1, "down20_first"
    return 0, 0, "neither"


def rows_for_interval(
    work: MintWork,
    interval: tuple[int, int, int],
    swaps: list[sqlite3.Row],
    policy: str,
) -> list[tuple[Any, ...]]:
    start, end, eligible = interval
    bucket_start = start - (start % GRID_SECONDS)
    bucket_count = math.ceil((end - bucket_start) / GRID_SECONDS)
    close = [0.0] * bucket_count
    high = [0.0] * bucket_count
    low = [0.0] * bucket_count
    buy = [0.0] * bucket_count
    sell = [0.0] * bucket_count
    tx = [0.0] * bucket_count
    buyers: list[set[str]] = [set() for _ in range(bucket_count)]
    sellers: list[set[str]] = [set() for _ in range(bucket_count)]
    last_swap_epoch = [0] * bucket_count
    for swap in swaps:
        timestamp = int(swap["block_time"])
        if not start <= timestamp < end:
            continue
        index = (timestamp - bucket_start) // GRID_SECONDS
        price = float(swap["pool_price_quote"] or swap["execution_price_quote"])
        if price <= 0:
            continue
        close[index] = price
        high[index] = max(high[index], price)
        low[index] = price if low[index] == 0 else min(low[index], price)
        amount = max(0.0, float(swap["quote_amount"]))
        side = str(swap["side"])
        trader = str(swap["trader"] or "")
        if side == "buy":
            buy[index] += amount
            if trader:
                buyers[index].add(trader)
        else:
            sell[index] += amount
            if trader:
                sellers[index].add(trader)
        tx[index] += 1.0
        last_swap_epoch[index] = max(last_swap_epoch[index], timestamp)
    last_price = 0.0
    last_trade = 0
    for index in range(bucket_count):
        if close[index] > 0:
            last_price = close[index]
            last_trade = last_swap_epoch[index]
        elif last_price > 0:
            close[index] = high[index] = low[index] = last_price
        if high[index] == 0 and last_price > 0:
            high[index] = low[index] = last_price
        last_swap_epoch[index] = last_trade
    buy_prefix = prefix(buy)
    sell_prefix = prefix(sell)
    tx_prefix = prefix(tx)
    rows: list[tuple[Any, ...]] = []
    future_buckets = FUTURE_SECONDS // GRID_SECONDS
    for index in range(bucket_count):
        epoch = bucket_start + index * GRID_SECONDS + GRID_SECONDS - 1
        if epoch < eligible or epoch + FUTURE_SECONDS >= end or close[index] <= 0:
            continue
        future_end = min(bucket_count, index + 1 + future_buckets)
        if future_end <= index + 1:
            continue
        current = close[index]
        future_highs = high[index + 1:future_end]
        future_lows = low[index + 1:future_end]
        if not future_highs or min(future_lows) <= 0:
            continue
        def prior_price(seconds: int) -> float:
            offset = seconds // GRID_SECONDS
            return close[max(0, index - offset)] or current

        def flow(seconds: int) -> tuple[float, float, float]:
            buckets = seconds // GRID_SECONDS
            b = range_sum(buy_prefix, index, buckets)
            s = range_sum(sell_prefix, index, buckets)
            return b, s, b / (b + s) if b + s > 0 else 0.5

        b15, s15, share15 = flow(15)
        b60, s60, share60 = flow(60)
        b300, s300, share300 = flow(300)
        previous_b15 = (
            buy_prefix[max(0, index + 1 - 3)]
            - buy_prefix[max(0, index + 1 - 6)]
        )
        unique_buyers = set().union(*buyers[max(0, index - 11):index + 1])
        unique_sellers = set().union(*sellers[max(0, index - 11):index + 1])
        past_high = max(high[max(0, index - 59):index + 1])
        end60 = min(future_end, index + 1 + 60 // GRID_SECONDS)
        prices60 = close[index + 1:end60]
        highs60 = high[index + 1:end60]
        lows60 = low[index + 1:end60]
        up_first, down_first, outcome = barrier_outcome(
            current, high, low, index + 1, future_end
        )
        rows.append((
            DATASET_VERSION, policy, work.mint, work.pool, work.migrated_epoch,
            epoch, start, end,
            math.log(current),
            safe_return(current, prior_price(15)),
            safe_return(current, prior_price(30)),
            safe_return(current, prior_price(60)),
            safe_return(current, prior_price(300)),
            current / past_high - 1.0 if past_high > 0 else 0.0,
            math.log1p(b15), math.log1p(s15), share15,
            math.log1p(b60), math.log1p(s60), share60,
            math.log1p(b300), math.log1p(s300), share300,
            signed_log(b15 - s15), signed_log(b60 - s60),
            math.log1p(range_sum(tx_prefix, index, 3)),
            math.log1p(range_sum(tx_prefix, index, 12)),
            math.log1p(range_sum(tx_prefix, index, 60)),
            math.log1p(len(unique_buyers)), math.log1p(len(unique_sellers)),
            math.log((b15 + 1e-9) / (previous_b15 + 1e-9)),
            math.log1p(max(0, epoch - last_swap_epoch[index])),
            math.log1p(max(0, epoch - start)),
            safe_return(prices60[-1], current),
            safe_return(close[future_end - 1], current),
            max(highs60) / current - 1.0,
            min(lows60) / current - 1.0,
            max(future_highs) / current - 1.0,
            min(future_lows) / current - 1.0,
            up_first, down_first, outcome,
        ))
    return rows


def process_mint(source_db: Path, work: MintWork, policy: str) -> list[tuple[Any, ...]]:
    uri = f"file:{source_db.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    lower = min(row[0] for row in work.intervals)
    upper = max(row[1] for row in work.intervals)
    swaps = conn.execute(
        """
        SELECT x.block_time,x.slot,x.side,x.quote_amount,x.execution_price_quote,
               x.pool_price_quote,x.trader
        FROM exact_swaps x
        JOIN exact_transactions t ON t.signature=x.signature
        WHERE x.mint=? AND x.decoder_version=?
          AND x.block_time>=? AND x.block_time<?
        ORDER BY x.block_time,x.slot,t.transaction_index,x.signature
        """,
        (work.mint, DECODER_VERSION, lower, upper),
    ).fetchall()
    conn.close()
    rows: list[tuple[Any, ...]] = []
    for interval in work.intervals:
        rows.extend(rows_for_interval(work, interval, swaps, policy))
    return rows


def main() -> int:
    args = parse_args()
    if args.days <= 0 or not 1 <= args.workers <= 32:
        raise SystemExit("invalid --days/--workers")
    ranges = [day_window(value, args.timezone) for value in descending_dates(args.start_date, args.days)]
    lower = min(row.start_epoch for row in ranges)
    upper = max(row.end_epoch_exclusive for row in ranges)
    work = load_work(args.source_db, args.policy_version, lower, upper)
    if not work:
        raise RuntimeError("no complete enrichment work selected")
    args.output_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(args.output_db)
    conn.executescript(SCHEMA)
    metadata_columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(dataset_metadata)")
    }
    if "source_quality_json" not in metadata_columns:
        conn.execute(
            "ALTER TABLE dataset_metadata ADD COLUMN source_quality_json TEXT NOT NULL DEFAULT '{}'"
        )
    quality = load_source_quality(args.source_db, args.policy_version, lower, upper)
    if args.replace:
        with conn:
            conn.execute("DELETE FROM trajectory_observations WHERE dataset_version=?", (DATASET_VERSION,))
            conn.execute("DELETE FROM dataset_metadata WHERE dataset_version=?", (DATASET_VERSION,))
    existing = conn.execute(
        "SELECT COUNT(*) FROM dataset_metadata WHERE dataset_version=?", (DATASET_VERSION,)
    ).fetchone()[0]
    if existing:
        raise RuntimeError(f"dataset version already exists: {DATASET_VERSION}; use --replace")
    insert_sql = (
        "INSERT INTO trajectory_observations VALUES(" + ",".join("?" for _ in range(42)) + ")"
    )
    total_rows = 0
    completed_mints = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process_mint, args.source_db, item, args.policy_version): item for item in work}
        for future in as_completed(futures):
            item = futures[future]
            rows = future.result()
            with conn:
                if rows:
                    conn.executemany(insert_sql, rows)
            total_rows += len(rows)
            completed_mints += 1
            if completed_mints % 100 == 0:
                print(json.dumps({"mints_complete": completed_mints, "rows": total_rows}))
    with conn:
        conn.execute(
            """
            INSERT INTO dataset_metadata (
                dataset_version,policy_version,grid_seconds,future_seconds,
                feature_columns_json,source_db,start_date,days,timezone,
                created_at_utc,causal_contract,source_quality_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                DATASET_VERSION, args.policy_version, GRID_SECONDS, FUTURE_SECONDS,
                json.dumps(FEATURE_COLUMNS), str(args.source_db.resolve()),
                args.start_date.isoformat(), args.days, args.timezone,
                datetime.now(timezone.utc).isoformat(),
                "features use t<=observation; labels use t>observation; future horizon must remain inside continuous decoded coverage",
                json.dumps(quality, sort_keys=True),
            ),
        )
    conn.close()
    print(json.dumps({
        "status": "complete",
        "dataset_version": DATASET_VERSION,
        "mints": len(work),
        "rows": total_rows,
        "output_db": str(args.output_db),
        "feature_count": len(FEATURE_COLUMNS),
        "source_quality": quality,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
