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
import hashlib
import json
import math
import os
import sqlite3
import statistics
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Iterable, Sequence

from backfill_daily import day_window, descending_dates
from ml_db import connect


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
POLICY_VERSION = "causal_enrichment_v1"
V2_POLICY_VERSION = "causal_enrichment_v2"
V3_POLICY_VERSION = "causal_enrichment_v3_complete"
V4_POLICY_VERSION = "causal_enrichment_v4_information"
RL_CURVE_POLICY_VERSION = "rl_curve_source_v1"
DEFAULT_WORKERS = min(8, os.cpu_count() or 4)
_THREAD_LOCAL = threading.local()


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
    launch_until_quiet: bool = False
    stratify_large_windows: bool = False
    stratified_slice_transactions: int = 100
    information_sampling: bool = False
    information_initial_seconds: int = 300
    information_context_seconds: int = 300
    information_outcome_seconds: int = 300
    information_change_ratio: float = 2.0
    information_activity_floor: int = 50
    stable_control_fraction: float = 0.10
    stable_control_block_seconds: int = 3_600
    stable_control_outcome_seconds: int = 300
    expansion_continuation_delay_seconds: int = 900
    expansion_continuation_fraction: float = 0.25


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
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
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
        policy.baseline_buckets,
        policy.reactivation_min_transactions,
        policy.hard_gap_seconds,
        policy.quiet_buckets_to_close,
        policy.initial_max_transactions,
        policy.reactivation_max_transactions,
        policy.stratified_slice_transactions,
        policy.information_initial_seconds,
        policy.information_context_seconds,
        policy.information_outcome_seconds,
        policy.information_activity_floor,
        policy.stable_control_block_seconds,
        policy.stable_control_outcome_seconds,
        policy.expansion_continuation_delay_seconds,
    )
    if any(value <= 0 for value in integer_positive):
        raise ValueError("policy durations, counts, and transaction caps must be positive")
    if policy.max_window_seconds < 0:
        raise ValueError("max_window_seconds cannot be negative")
    if policy.reactivation_multiple <= 1.0:
        raise ValueError("reactivation_multiple must be greater than one")
    if policy.max_reactivations_per_mint < 0:
        raise ValueError("max_reactivations_per_mint cannot be negative")
    if policy.information_change_ratio <= 1.0:
        raise ValueError("information_change_ratio must be greater than one")
    if not 0.0 <= policy.stable_control_fraction <= 1.0:
        raise ValueError("stable_control_fraction must be between zero and one")
    if not 0.0 <= policy.expansion_continuation_fraction <= 1.0:
        raise ValueError("expansion_continuation_fraction must be between zero and one")


def validate_workers(workers: int) -> None:
    if workers <= 0:
        raise ValueError("workers must be positive")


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
    hard_end = (
        trigger + policy.max_window_seconds if policy.max_window_seconds else None
    )
    quiet = 0
    last_end = trigger
    previous_epoch = buckets[trigger_index].epoch
    for bucket in buckets[trigger_index + 1 :]:
        missing = max(0, (bucket.epoch - previous_epoch) // policy.bucket_seconds - 1)
        quiet += missing
        if quiet >= policy.quiet_buckets_to_close:
            break
        if hard_end is not None and bucket.epoch >= hard_end:
            break
        quiet = quiet + 1 if bucket.transactions <= policy.quiet_max_transactions else 0
        last_end = bucket.epoch + policy.bucket_seconds
        previous_epoch = bucket.epoch
        if quiet >= policy.quiet_buckets_to_close:
            break
    natural_end = last_end + policy.post_roll_seconds
    return min(hard_end, natural_end) if hard_end is not None else natural_end


def allocate_slice_units(weights: Sequence[int], units: int) -> list[int]:
    """Allocate 100-transaction units deterministically across time slices."""
    if not weights or units < len(weights):
        raise ValueError("each selected slice requires at least one unit")
    allocation = [1] * len(weights)
    remaining = units - len(weights)
    if not remaining:
        return allocation
    total = sum(math.sqrt(max(1, value)) for value in weights)
    fractional: list[tuple[float, int]] = []
    assigned = 0
    for index, value in enumerate(weights):
        exact = remaining * math.sqrt(max(1, value)) / total
        whole = int(math.floor(exact))
        allocation[index] += whole
        assigned += whole
        fractional.append((exact - whole, index))
    for _, index in sorted(fractional, key=lambda row: (-row[0], row[1]))[
        : remaining - assigned
    ]:
        allocation[index] += 1
    return allocation


def stratify_window(window: Window, buckets: Sequence[Bucket], policy: Policy) -> list[Window]:
    """Spread an oversized window budget across its complete time range."""
    if (
        not policy.stratify_large_windows
        or window.estimated_transactions <= window.max_transactions
    ):
        return [window]
    segments: list[tuple[int, int, int]] = []
    first_end = min(
        window.end_epoch_exclusive,
        window.decision_eligible_epoch + policy.bucket_seconds,
    )
    first_estimate = estimate_transactions(
        buckets, window.start_epoch, first_end
    )
    if first_end > window.start_epoch and first_estimate:
        segments.append((window.start_epoch, first_end, first_estimate))
    cursor = first_end
    while cursor < window.end_epoch_exclusive:
        end = min(cursor + policy.bucket_seconds, window.end_epoch_exclusive)
        estimate = estimate_transactions(buckets, cursor, end)
        if estimate:
            segments.append((cursor, end, estimate))
        cursor = end
    if not segments:
        return [window]

    unit_size = policy.stratified_slice_transactions
    units = max(1, window.max_transactions // unit_size)
    if len(segments) > units:
        if units == 1:
            selected_indexes = [0]
        else:
            selected_indexes = sorted(
                {
                    round(index * (len(segments) - 1) / (units - 1))
                    for index in range(units)
                }
            )
        segments = [segments[index] for index in selected_indexes]
    allocations = allocate_slice_units([row[2] for row in segments], units)
    result: list[Window] = []
    for index, ((start, end, estimate), allocated_units) in enumerate(
        zip(segments, allocations)
    ):
        trigger = window.trigger_epoch if index == 0 else start
        result.append(
            replace(
                window,
                trigger_epoch=trigger,
                start_epoch=start,
                end_epoch_exclusive=end,
                decision_eligible_epoch=max(window.decision_eligible_epoch, start),
                selection_reason=f"{window.selection_reason}+stratified_slice",
                estimated_transactions=estimate,
                max_transactions=allocated_units * unit_size,
            )
        )
    return result


def campaign_for_epoch(campaigns: Sequence[sqlite3.Row], epoch: int) -> int | None:
    for row in campaigns:
        if int(row["start_epoch"]) <= epoch <= int(row["end_epoch"]) + 300:
            return int(row["campaign_ordinal"])
    return None


def selected_as_stable_control(mint: str, epoch: int, fraction: float) -> bool:
    """Deterministic Bernoulli sample independent of a coin's future outcome."""
    if fraction <= 0:
        return False
    if fraction >= 1:
        return True
    digest = hashlib.blake2b(f"{mint}:{epoch}".encode(), digest_size=8).digest()
    draw = int.from_bytes(digest, "big") / float(2**64)
    return draw < fraction


def information_reason(
    mint: str,
    bucket: Bucket,
    previous: Bucket | None,
    baseline: Sequence[int],
    policy: Policy,
) -> str | None:
    """Select causally observable buckets that add new market information."""
    if previous is not None and bucket.epoch - previous.epoch >= policy.hard_gap_seconds:
        if bucket.transactions >= policy.information_activity_floor:
            return "information_hard_gap_reactivation"

    median = statistics.median(baseline) if baseline else 0.0
    acceleration_threshold = max(
        policy.information_activity_floor,
        int(math.ceil(median * policy.information_change_ratio)),
    )
    # An acceleration is an onset, not every bucket in a sustained high-flow
    # regime. Repeatedly selecting the latter recreates continuous decoding.
    if bucket.transactions >= acceleration_threshold and (
        previous is None or previous.transactions < acceleration_threshold
    ):
        return "information_acceleration"

    return None


def stable_control_block(migrated_epoch: int, epoch: int, policy: Policy) -> int:
    return max(0, (epoch - migrated_epoch) // policy.stable_control_block_seconds)


def stable_control_selected(mint: str, block: int, policy: Policy) -> bool:
    return selected_as_stable_control(
        mint, block, policy.stable_control_fraction
    )


def information_family(reason: str | None) -> str | None:
    if reason in {
        "information_acceleration",
        "information_reacceleration",
        "information_hard_gap_reactivation",
    }:
        return "expansion"
    if reason == "information_deceleration":
        return "contraction"
    return None


def plan_information_mint(
    mint: str,
    pool: str,
    migrated_epoch: int,
    buckets: Sequence[Bucket],
    campaigns: Sequence[sqlite3.Row],
    policy: Policy,
) -> list[Window]:
    """Plan compact causal episodes rather than decoding an activity corpse.

    The launch is always retained. Later windows surround observable changes in
    activity, while a deterministic control sample represents stable periods.
    Every selected trigger includes pre-trigger context and post-trigger outcome
    time; decision_eligible_epoch prevents that outcome from becoming a feature.
    """
    if not buckets:
        return []
    initial_end = migrated_epoch + policy.information_initial_seconds
    windows = [
        Window(
            mint=mint,
            pool=pool,
            campaign_ordinal=campaign_for_epoch(campaigns, migrated_epoch),
            trigger_epoch=migrated_epoch,
            start_epoch=migrated_epoch,
            end_epoch_exclusive=initial_end,
            decision_eligible_epoch=migrated_epoch,
            selection_reason="information_migration_launch",
            estimated_transactions=estimate_transactions(
                buckets, migrated_epoch, initial_end
            ),
            max_transactions=policy.initial_max_transactions,
            priority=100,
        )
    ]

    history: deque[int] = deque(maxlen=policy.baseline_buckets)
    previous: Bucket | None = None
    covered_until = initial_end
    seen_control_blocks: set[int] = set()
    active_family: str | None = None
    neutral_buckets = 0
    expansion_peak = 0
    continuation_due: int | None = None
    for bucket in buckets:
        previous_epoch = previous.epoch if previous is not None else None
        baseline = completed_bucket_counts(
            history, previous_epoch, bucket.epoch, policy
        )
        trigger_epoch = bucket.epoch + policy.bucket_seconds
        reason = information_reason(mint, bucket, previous, baseline, policy)
        if reason == "information_hard_gap_reactivation":
            # A real inactivity gap is a new episode even if the last observed
            # bucket happened to belong to an expansion regime.
            active_family = None
            expansion_peak = 0
            continuation_due = None
        # Contraction is measured from the activity peak of an actual expansion
        # episode. Ordinary 2x noise in low/normal flow is not informative
        # enough to buy a full decode window.
        if expansion_peak:
            expansion_peak = max(expansion_peak, bucket.transactions)
            if (
                expansion_peak >= policy.information_activity_floor
                and bucket.transactions * policy.information_change_ratio
                <= expansion_peak
            ):
                reason = "information_deceleration"
                continuation_due = None
        if (
            reason is None
            and expansion_peak
            and continuation_due is not None
            and trigger_epoch >= continuation_due
        ):
            reason = "information_expansion_continuation"
            continuation_due = None
        family = information_family(reason)
        if family is None:
            neutral_buckets += 1
            # Hysteresis: one ordinary bucket does not reset the regime and
            # create a fresh copy of the same event moments later.
            if neutral_buckets >= 2:
                active_family = None
        else:
            neutral_buckets = 0
            if family == active_family:
                reason = None
            else:
                active_family = family
                expansion_peak = bucket.transactions if family == "expansion" else 0
                if family == "expansion":
                    continuation_due = (
                        trigger_epoch + policy.expansion_continuation_delay_seconds
                        if selected_as_stable_control(
                            mint,
                            trigger_epoch,
                            policy.expansion_continuation_fraction,
                        )
                        else None
                    )
        block = stable_control_block(migrated_epoch, bucket.epoch, policy)
        if (
            reason is None
            and family is None
            and trigger_epoch >= initial_end
            and trigger_epoch >= covered_until
            and block not in seen_control_blocks
            and bucket.transactions > 0
        ):
            seen_control_blocks.add(block)
            if stable_control_selected(mint, block, policy):
                reason = "information_stable_control"

        # A selected episode already contains every event inside it. Starting
        # more windows there adds no observations and can chain coverage across
        # hours. The next trigger must occur after the episode has ended.
        if reason is not None and trigger_epoch < covered_until:
            # The evidence is already inside a selected window. Preserve why
            # it mattered for auditability without extending the window.
            if reason not in windows[-1].selection_reason.split("+"):
                windows[-1] = replace(
                    windows[-1],
                    selection_reason=f"{windows[-1].selection_reason}+{reason}",
                    priority=max(
                        windows[-1].priority,
                        90 if "reactivation" in reason else 80,
                    ),
                )
        elif (
            trigger_epoch >= initial_end
            and trigger_epoch >= covered_until
            and reason is not None
        ):
            start = max(
                migrated_epoch,
                bucket.epoch - policy.information_context_seconds,
            )
            if reason == "information_stable_control":
                outcome_seconds = policy.stable_control_outcome_seconds
            else:
                outcome_seconds = policy.information_outcome_seconds
            end = trigger_epoch + outcome_seconds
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
                    priority=(
                        90 if "reactivation" in reason
                        else 80 if "acceleration" in reason
                        else 70 if "deceleration" in reason
                        else 60 if "continuation" in reason
                        else 40
                    ),
                )
            )
            covered_until = end
        missing = max(
            0,
            min(
                policy.baseline_buckets,
                0
                if previous is None
                else (bucket.epoch - previous.epoch) // policy.bucket_seconds - 1,
            ),
        )
        history.extend([0] * missing)
        history.append(bucket.transactions)
        previous = bucket
    return merge_windows(sorted(windows, key=lambda row: row.start_epoch), buckets)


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
    if policy.launch_until_quiet:
        first_index = next(
            (index for index, row in enumerate(buckets) if row.epoch >= migrated_epoch),
            0,
        )
        first_end = close_epoch(buckets, first_index, policy)
    else:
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
    covered_until = first_end
    for index, bucket in enumerate(buckets):
        baseline = completed_bucket_counts(history, previous_epoch, bucket.epoch, policy)
        eligible, reason = is_reactivation(bucket, baseline, previous_epoch, policy)
        trigger_epoch = bucket.epoch + policy.bucket_seconds
        already_covered = trigger_epoch < covered_until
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
            covered_until = end
            reactivations += 1
        history.extend([0] * max(0, min(
            policy.baseline_buckets,
            0 if previous_epoch is None else (bucket.epoch - previous_epoch) // policy.bucket_seconds - 1,
        )))
        history.append(bucket.transactions)
        previous_epoch = bucket.epoch
    merged = merge_windows(sorted(windows, key=lambda row: row.start_epoch), buckets)
    return [
        slice_window
        for window in merged
        for slice_window in stratify_window(window, buckets, policy)
    ]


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


def thread_read_connection(path: Path) -> sqlite3.Connection:
    """Return one read-only SQLite connection per planner worker."""
    resolved = str(path.resolve())
    cached_path = getattr(_THREAD_LOCAL, "db_path", None)
    conn = getattr(_THREAD_LOCAL, "conn", None)
    if conn is None or cached_path != resolved:
        if conn is not None:
            conn.close()
        conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        _THREAD_LOCAL.conn = conn
        _THREAD_LOCAL.db_path = resolved
    return conn


def plan_selected_mint(
    task: tuple[Path, str, str, int, Policy],
) -> list[Window]:
    db_path, mint, pool, migrated_epoch, policy = task
    conn = thread_read_connection(db_path)
    planner = plan_information_mint if policy.information_sampling else plan_mint
    return planner(
        mint,
        pool,
        migrated_epoch,
        load_buckets(conn, mint, policy.bucket_seconds),
        load_campaigns(conn, mint),
        policy,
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
    v2 = args.policy_version == V2_POLICY_VERSION
    v3 = args.policy_version == V3_POLICY_VERSION
    v4 = args.policy_version in {V4_POLICY_VERSION, RL_CURVE_POLICY_VERSION}
    causal_until_quiet = v2 or v3
    policy = Policy(
        reactivation_min_transactions=args.reactivation_min_transactions,
        reactivation_multiple=args.reactivation_multiple,
        initial_max_transactions=args.initial_max_transactions,
        reactivation_max_transactions=args.reactivation_max_transactions,
        max_reactivations_per_mint=(
            1_000_000 if causal_until_quiet else args.max_reactivations_per_mint
        ),
        max_window_seconds=0 if causal_until_quiet else Policy.max_window_seconds,
        launch_until_quiet=causal_until_quiet,
        # v2 sampled oversized active windows to fit transaction budgets. v3
        # retains the same causal dead-gap selection but keeps every selected
        # second; the decoder paginates those windows to exhaustion.
        stratify_large_windows=v2,
        information_sampling=v4,
        information_initial_seconds=300 if v4 else Policy.information_initial_seconds,
    )
    validate_policy(policy)
    validate_workers(args.workers)
    conn = connect(args.ml_db)
    day_windows = [
        day_window(value, args.timezone)
        for value in descending_dates(args.start_date, args.days)
    ]
    lower = min(row.start_epoch for row in day_windows)
    upper = max(row.end_epoch_exclusive for row in day_windows)
    selected = [
        (args.ml_db, row["mint"], row["pool"], int(row["migrated_epoch"]), policy)
        for row in selected_mints(conn, lower, upper)
    ]
    planned: list[Window] = []
    if args.workers == 1:
        results = map(plan_selected_mint, selected)
        for windows in results:
            planned.extend(windows)
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            for windows in executor.map(plan_selected_mint, selected):
                planned.extend(windows)
    coins = len(selected)
    if args.write_plan:
        store_plan(conn, args.policy_version, planned, args.replace_policy)
    summary = {
        "policy_version": args.policy_version,
        "workers": args.workers,
        "policy": asdict(policy),
        "coins": coins,
        "windows": len(planned),
        "launch_windows": sum("migration_launch" in row.selection_reason for row in planned),
        "reactivation_windows": sum("migration_launch" not in row.selection_reason for row in planned),
        "estimated_transactions_in_windows": sum(row.estimated_transactions for row in planned),
        "bounded_transactions": (
            sum(min(row.estimated_transactions, row.max_transactions) for row in planned)
            if v2
            else sum(row.estimated_transactions for row in planned)
        ),
        "estimated_rpc_credits": math.ceil(
            (
                sum(min(row.estimated_transactions, row.max_transactions) for row in planned)
                if v2
                else sum(row.estimated_transactions for row in planned)
            ) / 100
        ) * 50,
        "complete_selected_windows": v3 or v4,
        "transaction_caps_enforced_by_decoder": False,
        "stored": args.write_plan,
        "helius_credits_spent": 0,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
