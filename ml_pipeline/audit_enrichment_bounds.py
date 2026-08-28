#!/usr/bin/env python3
"""Audit enrichment windows affected by transaction and reactivation bounds."""

from __future__ import annotations

import argparse
import csv
import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path

from backfill_daily import day_window, descending_dates
from ml_db import connect
from plan_enrichment_windows import (
    DEFAULT_DB,
    DEFAULT_WORKERS,
    Policy,
    load_buckets,
    load_campaigns,
    plan_mint,
    selected_mints,
    thread_read_connection,
    validate_workers,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def is_launch(reason: str) -> bool:
    return "migration_launch" in reason


def bounded_transactions(windows) -> int:
    return sum(min(row.estimated_transactions, row.max_transactions) for row in windows)


def audit_mint(task):
    db_path, mint, pool, migrated_epoch, policy = task
    conn = thread_read_connection(db_path)
    buckets = load_buckets(conn, mint, policy.bucket_seconds)
    campaigns = load_campaigns(conn, mint)
    current = plan_mint(mint, pool, migrated_epoch, buckets, campaigns, policy)
    no_reactivation_limit = plan_mint(
        mint,
        pool,
        migrated_epoch,
        buckets,
        campaigns,
        replace(policy, max_reactivations_per_mint=1_000_000),
    )
    current_reactivations = sum(not is_launch(row.selection_reason) for row in current)
    unlimited_reactivations = sum(
        not is_launch(row.selection_reason) for row in no_reactivation_limit
    )
    capped = [row for row in current if row.estimated_transactions > row.max_transactions]
    time_capped = [
        row
        for row in current
        if not is_launch(row.selection_reason)
        and row.end_epoch_exclusive >= row.trigger_epoch + policy.max_window_seconds
    ]
    return {
        "mint": mint,
        "pool": pool,
        "current_windows": len(current),
        "current_reactivation_windows": current_reactivations,
        "unlimited_reactivation_windows": unlimited_reactivations,
        "skipped_reactivation_windows": max(
            0, unlimited_reactivations - current_reactivations
        ),
        "capped_windows": len(capped),
        "time_capped_windows": len(time_capped),
        "largest_window_transactions": max(
            (row.estimated_transactions for row in current), default=0
        ),
        "transactions_discarded_by_window_caps": sum(
            max(0, row.estimated_transactions - row.max_transactions) for row in current
        ),
        "current_bounded_transactions": bounded_transactions(current),
        "current_window_transactions": sum(row.estimated_transactions for row in current),
        "no_reactivation_limit_bounded_transactions": bounded_transactions(
            no_reactivation_limit
        ),
        "fully_unbounded_transactions": sum(
            row.estimated_transactions for row in no_reactivation_limit
        ),
    }


def credits(transactions: int) -> int:
    return math.ceil(transactions / 10)


def main() -> int:
    args = parse_args()
    validate_workers(args.workers)
    conn = connect(args.ml_db)
    windows = [
        day_window(value, args.timezone)
        for value in descending_dates(args.start_date, args.days)
    ]
    lower = min(row.start_epoch for row in windows)
    upper = max(row.end_epoch_exclusive for row in windows)
    policy = Policy()
    tasks = [
        (args.ml_db, row["mint"], row["pool"], int(row["migrated_epoch"]), policy)
        for row in selected_mints(conn, lower, upper)
    ]
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        rows = list(executor.map(audit_mint, tasks))
    affected = [
        row
        for row in rows
        if row["skipped_reactivation_windows"]
        or row["capped_windows"]
        or row["time_capped_windows"]
    ]
    affected.sort(
        key=lambda row: (
            row["transactions_discarded_by_window_caps"],
            row["skipped_reactivation_windows"],
        ),
        reverse=True,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(affected[0]) if affected else [])
        if affected:
            writer.writeheader()
            writer.writerows(affected)

    current_bounded = sum(row["current_bounded_transactions"] for row in rows)
    current_unbounded = sum(row["current_window_transactions"] for row in rows)
    no_limit_bounded = sum(
        row["no_reactivation_limit_bounded_transactions"] for row in rows
    )
    fully_unbounded = sum(row["fully_unbounded_transactions"] for row in rows)
    summary = {
        "coins": len(rows),
        "affected_coins": len(affected),
        "coins_with_transaction_caps": sum(row["capped_windows"] > 0 for row in rows),
        "capped_windows": sum(row["capped_windows"] for row in rows),
        "coins_with_time_caps": sum(row["time_capped_windows"] > 0 for row in rows),
        "time_capped_windows": sum(row["time_capped_windows"] for row in rows),
        "coins_with_skipped_reactivations": sum(
            row["skipped_reactivation_windows"] > 0 for row in rows
        ),
        "skipped_reactivation_windows": sum(
            row["skipped_reactivation_windows"] for row in rows
        ),
        "current_estimated_credits": credits(current_bounded),
        "additional_credits_remove_transaction_caps_only": (
            credits(current_unbounded) - credits(current_bounded)
        ),
        "additional_credits_remove_reactivation_limit_only": (
            credits(no_limit_bounded) - credits(current_bounded)
        ),
        "additional_credits_remove_both": (
            credits(fully_unbounded) - credits(current_bounded)
        ),
        "report": str(args.output),
        "helius_credits_spent": 0,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
