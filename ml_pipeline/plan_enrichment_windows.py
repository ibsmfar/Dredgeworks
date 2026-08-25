#!/usr/bin/env python3
"""Plan causal, bounded exact-transaction enrichment windows.

This script is local-only and spends zero RPC credits. It converts the coarse
five-minute activity map into windows that an online observer could have opened:
the migration itself, or a later bucket whose completed activity crosses a
reactivation threshold. Pre-roll is retained as context, but
``decision_eligible_epoch`` prevents it from becoming look-ahead information.

The default invocation only prints a plan summary. Pass ``--write-plan`` to
store it in ``enrichment_windows``.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
from collections import deque
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Iterable, Sequence

from backfill_daily import day_window, descending_dates
from ml_db import connect


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
POLICY_VERSION = "causal_enrichment_v1"


@dataclass(frozen=True)
class Policy:
    bucket_seconds: int = 300
    pre_roll_seconds: int = 300
    post_roll_seconds: int = 300
    initial_window_seconds: int = 1_800
    max_window_seconds: int = 3_600
    baseline_buckets: int = 12
    reactivation_min_transactions: int = 50
    reactivation_multiple: float = 4.0
    hard_gap_seconds: int = 1_800
    quiet_max_transactions: int = 5
    quiet_buckets_to_close: int = 3
    initial_max_transactions: int = 2_000
    reactivation_max_transactions: int = 1_500
    max_reactivations_per_mint: int = 4


@dataclass(frozen=True)
class Bucket:
    epoch: int
    transactions: int


@dataclass(frozen=True)
class Window:
    mint: str
    pool: str
    campaign_ordinal: int | None
    trigger_epoch: int
    start_epoch: int
    end_epoch_exclusive: int
    decision_eligible_epoch: int
    selection_reason: str
    estimated_transactions: int
    max_transactions: int
    priority: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--policy-version", default=POLICY_VERSION)
    parser.add_argument("--write-plan", action="store_true")
    parser.add_argument("--replace-policy", action="store_true")
    parser.add_argument("--reactivation-min-transactions", type=int, default=50)
    parser.add_argument("--reactivation-multiple", type=float, default=4.0)
    parser.add_argument("--initial-max-transactions", type=int, default=2_000)
    parser.add_argument("--reactivation-max-transactions", type=int, default=1_500)
    parser.add_argument("--max-reactivations-per-mint", type=int, default=4)
    return parser.parse_args()


def validate_policy(policy: Policy) -> None:
    integer_positive = (
        policy.bucket_seconds,
        policy.pre_roll_seconds,
        policy.post_roll_seconds,
        policy.initial_window_seconds,
        policy.max_window_seconds,
        policy.baseline_buckets,
        policy.reactivation_min_transactions,
        policy.hard_gap_seconds,
        policy.quiet_buckets_to_close,
        policy.initial_max_transactions,
        policy.reactivation_max_transactions,
    )
    if any(value <= 0 for value in integer_positive):
        raise ValueError("policy durations, counts, and transaction caps must be positive")
    if policy.reactivation_multiple <= 1.0:
        raise ValueError("reactivation_multiple must be greater than one")
    if policy.max_reactivations_per_mint < 0:
        raise ValueError("max_reactivations_per_mint cannot be negative")


def completed_bucket_counts(
    history: deque[int], previous_epoch: int | None, current_epoch: int, policy: Policy
) -> list[int]:
    """Return a causal baseline with bounded implicit zero buckets."""
    values = list(history)
    if previous_epoch is not None:
        missing = max(0, (current_epoch - previous_epoch) // policy.bucket_seconds - 1)
        values.extend([0] * min(missing, policy.baseline_buckets))
    return values[-policy.baseline_buckets :]


def is_reactivation(
    bucket: Bucket,
    baseline: Sequence[int],
    previous_epoch: int | None,
    policy: Policy,
) -> tuple[bool, str]:
    hard_gap = previous_epoch is not None and bucket.epoch - previous_epoch >= policy.hard_gap_seconds
    median = statistics.median(baseline) if baseline else 0.0
    threshold = max(
        policy.reactivation_min_transactions,
        int(math.ceil(median * policy.reactivation_multiple)),
    )
    if bucket.transactions < policy.reactivation_min_transactions:
        return False, "below_absolute_floor"
    if hard_gap:
        return True, "hard_gap_reactivation"
    if bucket.transactions >= threshold:
        return True, "activity_acceleration"
    return False, "below_relative_floor"


def estimate_transactions(buckets: Sequence[Bucket], start: int, end: int) -> int:
    return sum(row.transactions for row in buckets if start <= row.epoch < end)


def close_epoch(buckets: Sequence[Bucket], trigger_index: int, policy: Policy) -> int:
    trigger = buckets[trigger_index].epoch + policy.bucket_seconds
    hard_end = trigger + policy.max_window_seconds
    quiet = 0
    last_end = trigger
    previous_epoch = buckets[trigger_index].epoch
    for bucket in buckets[trigger_index + 1 :]:
        missing = max(0, (bucket.epoch - previous_epoch) // policy.bucket_seconds - 1)
        quiet += missing
        if quiet >= policy.quiet_buckets_to_close:
            break
        if bucket.epoch >= hard_end:
            break
        quiet = quiet + 1 if bucket.transactions <= policy.quiet_max_transactions else 0
        last_end = bucket.epoch + policy.bucket_seconds
        previous_epoch = bucket.epoch
        if quiet >= policy.quiet_buckets_to_close:
            break
    return min(hard_end, last_end + policy.post_roll_seconds)


def campaign_for_epoch(campaigns: Sequence[sqlite3.Row], epoch: int) -> int | None:
    for row in campaigns:
        if int(row["start_epoch"]) <= epoch <= int(row["end_epoch"]) + 300:
            return int(row["campaign_ordinal"])
    return None


def merge_windows(windows: Sequence[Window], buckets: Sequence[Bucket]) -> list[Window]:
    if not windows:
        return []
    merged: list[Window] = [windows[0]]
    for current in windows[1:]:
        previous = merged[-1]
        if current.start_epoch >= previous.end_epoch_exclusive:
            merged.append(current)
            continue
        end = max(previous.end_epoch_exclusive, current.end_epoch_exclusive)
        merged[-1] = replace(
            previous,
            end_epoch_exclusive=end,
            selection_reason=f"{previous.selection_reason}+{current.selection_reason}",
            estimated_transactions=estimate_transactions(buckets, previous.start_epoch, end),
            max_transactions=previous.max_transactions + current.max_transactions,
            priority=max(previous.priority, current.priority),
        )
    return merged


def plan_mint(
    mint: str,
    pool: str,
    migrated_epoch: int,
    buckets: Sequence[Bucket],
    campaigns: Sequence[sqlite3.Row],
    policy: Policy,
) -> list[Window]:
    if not buckets:
        return []
    first_end = min(
        migrated_epoch + policy.initial_window_seconds,
        migrated_epoch + policy.max_window_seconds,
    )
    windows = [
        Window(
            mint=mint,
            pool=pool,
            campaign_ordinal=campaign_for_epoch(campaigns, migrated_epoch),
            trigger_epoch=migrated_epoch,
            start_epoch=migrated_epoch,
            end_epoch_exclusive=first_end,
            decision_eligible_epoch=migrated_epoch,
            selection_reason="migration_launch",
            estimated_transactions=estimate_transactions(buckets, migrated_epoch, first_end),
            max_transactions=policy.initial_max_transactions,
            priority=100,
        )
    ]

    history: deque[int] = deque(maxlen=policy.baseline_buckets)
    previous_epoch: int | None = None
    reactivations = 0
    for index, bucket in enumerate(buckets):
        baseline = completed_bucket_counts(history, previous_epoch, bucket.epoch, policy)
        eligible, reason = is_reactivation(bucket, baseline, previous_epoch, policy)
        trigger_epoch = bucket.epoch + policy.bucket_seconds
        already_covered = any(
            row.start_epoch <= trigger_epoch < row.end_epoch_exclusive for row in windows
        )
        if eligible and not already_covered and reactivations < policy.max_reactivations_per_mint:
            start = max(migrated_epoch, trigger_epoch - policy.pre_roll_seconds)
            end = close_epoch(buckets, index, policy)
            windows.append(
                Window(
                    mint=mint,
                    pool=pool,
                    campaign_ordinal=campaign_for_epoch(campaigns, bucket.epoch),
                    trigger_epoch=trigger_epoch,
                    start_epoch=start,
                    end_epoch_exclusive=end,
                    decision_eligible_epoch=trigger_epoch,
                    selection_reason=reason,
                    estimated_transactions=estimate_transactions(buckets, start, end),
                    max_transactions=policy.reactivation_max_transactions,
                    priority=80 if reason == "hard_gap_reactivation" else 60,
                )
            )
            reactivations += 1
        history.extend([0] * max(0, min(
            policy.baseline_buckets,
            0 if previous_epoch is None else (bucket.epoch - previous_epoch) // policy.bucket_seconds - 1,
        )))
        history.append(bucket.transactions)
        previous_epoch = bucket.epoch
    return merge_windows(sorted(windows, key=lambda row: row.start_epoch), buckets)


def selected_mints(
    conn: sqlite3.Connection, start_epoch: int, end_epoch_exclusive: int
) -> Iterable[sqlite3.Row]:
    return conn.execute(
        """
        SELECT g.mint, g.pool, g.migrated_epoch
        FROM graduated_mints g
        JOIN pool_activity_scans s ON s.mint=g.mint AND s.status='complete'
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
        ORDER BY g.migrated_epoch, g.mint
        """,
        (start_epoch, end_epoch_exclusive),
    )


def load_buckets(conn: sqlite3.Connection, mint: str, bucket_seconds: int) -> list[Bucket]:
    return [
        Bucket(int(row[0]), int(row[1]))
        for row in conn.execute(
            """
            SELECT bucket_start_epoch, transaction_count
            FROM pool_activity_buckets
            WHERE mint=? AND bucket_seconds=?
            ORDER BY bucket_start_epoch
            """,
            (mint, bucket_seconds),
        )
    ]


def load_campaigns(conn: sqlite3.Connection, mint: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT campaign_ordinal, start_epoch, end_epoch
            FROM activity_campaigns WHERE mint=?
            ORDER BY campaign_ordinal
            """,
            (mint,),
        )
    )


def store_plan(
    conn: sqlite3.Connection, policy_version: str, windows: Sequence[Window], replace_policy: bool
) -> None:
    with conn:
        if replace_policy:
            active = conn.execute(
                """
                SELECT COUNT(*) FROM enrichment_window_scans s
                JOIN enrichment_windows w ON w.id=s.window_id
                WHERE w.policy_version=? AND s.status NOT IN ('pending')
                """,
                (policy_version,),
            ).fetchone()[0]
            if active:
                raise RuntimeError("cannot replace a policy that already has scan progress")
            conn.execute("DELETE FROM enrichment_windows WHERE policy_version=?", (policy_version,))
        conn.executemany(
            """
            INSERT INTO enrichment_windows (
                policy_version, mint, pool, campaign_ordinal, trigger_epoch,
                start_epoch, end_epoch_exclusive, decision_eligible_epoch,
                selection_reason, estimated_transactions, max_transactions, priority
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(policy_version, mint, trigger_epoch) DO UPDATE SET
                start_epoch=excluded.start_epoch,
                end_epoch_exclusive=excluded.end_epoch_exclusive,
                decision_eligible_epoch=excluded.decision_eligible_epoch,
                selection_reason=excluded.selection_reason,
                estimated_transactions=excluded.estimated_transactions,
                max_transactions=excluded.max_transactions,
                priority=excluded.priority,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """,
            [
                (
                    policy_version,
                    row.mint,
                    row.pool,
                    row.campaign_ordinal,
                    row.trigger_epoch,
                    row.start_epoch,
                    row.end_epoch_exclusive,
                    row.decision_eligible_epoch,
                    row.selection_reason,
                    row.estimated_transactions,
                    row.max_transactions,
                    row.priority,
                )
                for row in windows
            ],
        )


def main() -> int:
    args = parse_args()
    policy = Policy(
        reactivation_min_transactions=args.reactivation_min_transactions,
        reactivation_multiple=args.reactivation_multiple,
        initial_max_transactions=args.initial_max_transactions,
        reactivation_max_transactions=args.reactivation_max_transactions,
        max_reactivations_per_mint=args.max_reactivations_per_mint,
    )
    validate_policy(policy)
    conn = connect(args.ml_db)
    day_windows = [
        day_window(value, args.timezone)
        for value in descending_dates(args.start_date, args.days)
    ]
    lower = min(row.start_epoch for row in day_windows)
    upper = max(row.end_epoch_exclusive for row in day_windows)
    planned: list[Window] = []
    coins = 0
    for row in selected_mints(conn, lower, upper):
        coins += 1
        buckets = load_buckets(conn, row["mint"], policy.bucket_seconds)
        planned.extend(
            plan_mint(
                row["mint"],
                row["pool"],
                int(row["migrated_epoch"]),
                buckets,
                load_campaigns(conn, row["mint"]),
                policy,
            )
        )
    if args.write_plan:
        store_plan(conn, args.policy_version, planned, args.replace_policy)
    summary = {
        "policy_version": args.policy_version,
        "policy": asdict(policy),
        "coins": coins,
        "windows": len(planned),
        "launch_windows": sum("migration_launch" in row.selection_reason for row in planned),
        "reactivation_windows": sum("migration_launch" not in row.selection_reason for row in planned),
        "estimated_transactions_in_windows": sum(row.estimated_transactions for row in planned),
        "bounded_transactions": sum(
            min(row.estimated_transactions, row.max_transactions) for row in planned
        ),
        "estimated_rpc_credits": math.ceil(
            sum(min(row.estimated_transactions, row.max_transactions) for row in planned) / 10
        ),
        "stored": args.write_plan,
        "helius_credits_spent": 0,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
