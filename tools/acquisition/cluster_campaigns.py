#!/usr/bin/env python3
"""Cluster locally stored activity buckets into distinct trading campaigns."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from statistics import median
from typing import Any, Sequence

from backfill_daily import day_window, descending_dates
from ml_db import connect


ALGORITHM_VERSION = "activity_hysteresis_v1"
DEFAULT_DB = Path("data/ml_universe/universe.sqlite")


@dataclass(frozen=True)
class Bucket:
    epoch: int
    total: int
    success: int
    failed: int


@dataclass(frozen=True)
class Campaign:
    ordinal: int
    start_epoch: int
    end_epoch: int
    peak_epoch: int
    transaction_count: int
    successful_count: int
    failed_count: int
    active_buckets: int
    span_seconds: int
    peak_bucket_transactions: int
    mean_active_bucket_transactions: float
    preceding_gap_seconds: int | None
    split_reason: str


@dataclass(frozen=True)
class ClusterConfig:
    bucket_seconds: int = 300
    hard_gap_seconds: int = 1800
    valley_min_buckets: int = 3
    valley_peak_ratio: float = 0.10
    valley_absolute_max: int = 5
    reactivation_multiple: float = 4.0
    reactivation_min_transactions: int = 10


def summarize_campaign(
    rows: Sequence[Bucket], ordinal: int, preceding_gap: int | None, split_reason: str, bucket_seconds: int
) -> Campaign:
    peak = max(rows, key=lambda row: (row.total, -row.epoch))
    total = sum(row.total for row in rows)
    return Campaign(
        ordinal=ordinal,
        start_epoch=rows[0].epoch,
        end_epoch=rows[-1].epoch + bucket_seconds,
        peak_epoch=peak.epoch,
        transaction_count=total,
        successful_count=sum(row.success for row in rows),
        failed_count=sum(row.failed for row in rows),
        active_buckets=len(rows),
        span_seconds=rows[-1].epoch + bucket_seconds - rows[0].epoch,
        peak_bucket_transactions=peak.total,
        mean_active_bucket_transactions=total / len(rows),
        preceding_gap_seconds=preceding_gap,
        split_reason=split_reason,
    )


def cluster_buckets(rows: Sequence[Bucket], config: ClusterConfig) -> list[Campaign]:
    if not rows:
        return []
    ordered = sorted(rows, key=lambda row: row.epoch)
    groups: list[tuple[list[Bucket], int | None, str]] = []
    current = [ordered[0]]
    preceding_gap: int | None = None
    split_reason = "migration_activity"
    peak_so_far = ordered[0].total
    valley: list[Bucket] = []

    for row in ordered[1:]:
        gap = row.epoch - current[-1].epoch
        if gap >= config.hard_gap_seconds:
            groups.append((current, preceding_gap, split_reason))
            current = [row]
            preceding_gap = gap
            split_reason = "hard_inactivity_gap"
            peak_so_far = row.total
            valley = []
            continue

        valley_ceiling = max(
            config.valley_absolute_max,
            int(round(peak_so_far * config.valley_peak_ratio)),
        )
        if row.total <= valley_ceiling:
            valley.append(row)
            current.append(row)
            continue

        if len(valley) >= config.valley_min_buckets:
            valley_baseline = max(1.0, float(median(bucket.total for bucket in valley)))
            reactivated = (
                row.total >= config.reactivation_min_transactions
                and row.total >= valley_baseline * config.reactivation_multiple
            )
            if reactivated:
                groups.append((current, preceding_gap, split_reason))
                current = [row]
                preceding_gap = gap
                split_reason = "valley_reactivation"
                peak_so_far = row.total
                valley = []
                continue

        valley = []
        current.append(row)
        peak_so_far = max(peak_so_far, row.total)

    groups.append((current, preceding_gap, split_reason))
    return [
        summarize_campaign(group, ordinal, gap, reason, config.bucket_seconds)
        for ordinal, (group, gap, reason) in enumerate(groups, start=1)
    ]


def load_and_cluster(db_path: Path, mint: str, config: ClusterConfig) -> tuple[str, str, list[Campaign]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    token = conn.execute("SELECT pool FROM graduated_mints WHERE mint=?", (mint,)).fetchone()
    rows = conn.execute(
        """
        SELECT bucket_start_epoch, transaction_count, successful_count, failed_count
        FROM pool_activity_buckets
        WHERE mint=? AND bucket_seconds=?
        ORDER BY bucket_start_epoch
        """,
        (mint, config.bucket_seconds),
    ).fetchall()
    conn.close()
    buckets = [
        Bucket(
            epoch=row["bucket_start_epoch"],
            total=row["transaction_count"],
            success=row["successful_count"],
            failed=row["failed_count"],
        )
        for row in rows
    ]
    return mint, token["pool"], cluster_buckets(buckets, config)


def store_campaigns(
    conn: sqlite3.Connection, mint: str, pool: str, campaigns: Sequence[Campaign]
) -> None:
    with conn:
        conn.execute(
            "DELETE FROM activity_campaigns WHERE mint=? AND algorithm_version=?",
            (mint, ALGORITHM_VERSION),
        )
        conn.executemany(
            """
            INSERT INTO activity_campaigns (
                mint, pool, algorithm_version, campaign_ordinal,
                start_epoch, end_epoch, peak_epoch, transaction_count,
                successful_count, failed_count, active_buckets, span_seconds,
                peak_bucket_transactions, mean_active_bucket_transactions,
                preceding_gap_seconds, split_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    mint,
                    pool,
                    ALGORITHM_VERSION,
                    campaign.ordinal,
                    campaign.start_epoch,
                    campaign.end_epoch,
                    campaign.peak_epoch,
                    campaign.transaction_count,
                    campaign.successful_count,
                    campaign.failed_count,
                    campaign.active_buckets,
                    campaign.span_seconds,
                    campaign.peak_bucket_transactions,
                    campaign.mean_active_bucket_transactions,
                    campaign.preceding_gap_seconds,
                    campaign.split_reason,
                )
                for campaign in campaigns
            ],
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
    parser.add_argument("--bucket-seconds", type=int, default=300)
    parser.add_argument("--hard-gap-minutes", type=int, default=30)
    parser.add_argument("--valley-min-buckets", type=int, default=3)
    parser.add_argument("--valley-peak-ratio", type=float, default=0.10)
    parser.add_argument("--valley-absolute-max", type=int, default=5)
    parser.add_argument("--reactivation-multiple", type=float, default=4.0)
    parser.add_argument("--reactivation-min-transactions", type=int, default=10)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.workers < 1 or args.workers > 16:
        raise SystemExit("workers must be between 1 and 16")
    config = ClusterConfig(
        bucket_seconds=args.bucket_seconds,
        hard_gap_seconds=args.hard_gap_minutes * 60,
        valley_min_buckets=args.valley_min_buckets,
        valley_peak_ratio=args.valley_peak_ratio,
        valley_absolute_max=args.valley_absolute_max,
        reactivation_multiple=args.reactivation_multiple,
        reactivation_min_transactions=args.reactivation_min_transactions,
    )
    conn = connect(args.ml_db)
    windows = [
        day_window(value, args.timezone)
        for value in descending_dates(args.start_date, args.days)
    ]
    mints: list[str] = []
    for window in windows:
        mints.extend(
            row["mint"]
            for row in conn.execute(
                """
                SELECT g.mint FROM graduated_mints g
                JOIN pool_activity_scans s ON s.mint=g.mint AND s.status='complete'
                WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
                ORDER BY g.migrated_epoch
                """,
                (window.start_epoch, window.end_epoch_exclusive),
            )
        )
    mints = list(dict.fromkeys(mints))
    campaign_count = 0
    empty_count = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(load_and_cluster, args.ml_db, mint, config) for mint in mints]
        for future in as_completed(futures):
            mint, pool, campaigns = future.result()
            store_campaigns(conn, mint, pool, campaigns)
            campaign_count += len(campaigns)
            empty_count += int(not campaigns)

    summary = {
        "algorithm": ALGORITHM_VERSION,
        "coins": len(mints),
        "campaigns": campaign_count,
        "coins_without_activity": empty_count,
        "workers": args.workers,
        "config": asdict(config),
        "helius_credits": 0,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
