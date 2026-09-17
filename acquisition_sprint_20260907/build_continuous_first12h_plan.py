#!/usr/bin/env python3
"""Freeze and plan continuous primary-pool histories for all Aug 4-Sep 7 graduates."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml_pipeline"))
from backfill_daily import RpcClient
from probe_pump_migrations_helius import get_api_key


DEFAULT_DB = ROOT / "data/ml_universe/universe.sqlite"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "continuous_first12h"
SOURCE_POLICY = "rl_curve_source_v1"
UTC = timezone.utc


def atomic_json(path: Path, value: object) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def finalized_cutoff() -> tuple[int, int]:
    key = get_api_key()
    if not key:
        raise RuntimeError("Helius API key is required to freeze finalized cutoff")
    rpc = RpcClient(key, timeout=30, retries=5)
    slot = int(rpc.call("getSlot", [{"commitment": "finalized"}]))
    epoch = rpc.call("getBlockTime", [slot])
    if epoch is None:
        raise RuntimeError(f"finalized slot {slot} has no block time")
    return slot, int(epoch)


def cohort_bounds(first: date, last: date) -> tuple[int, int]:
    zone = ZoneInfo("America/Toronto")
    lower = int(datetime.combine(first, time.min, tzinfo=zone).timestamp())
    upper = int(datetime.combine(last + timedelta(days=1), time.min, tzinfo=zone).timestamp())
    return lower, upper


def split_segments(start: int, end: int, buckets: list[tuple[int, int]], target: int) -> list[dict]:
    if end <= start:
        return []
    segments: list[dict] = []
    segment_start = start
    estimate = 0
    for bucket_epoch, count in buckets:
        if bucket_epoch < start or bucket_epoch >= end:
            continue
        if estimate and estimate + count > target and bucket_epoch > segment_start:
            segments.append({"start_epoch": segment_start, "end_epoch_exclusive": bucket_epoch,
                             "estimated_transactions": estimate})
            segment_start = bucket_epoch
            estimate = 0
        estimate += count
    segments.append({"start_epoch": segment_start, "end_epoch_exclusive": end,
                     "estimated_transactions": estimate})
    return segments


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--first-cohort", type=date.fromisoformat, default=date(2026, 8, 4))
    parser.add_argument("--last-cohort", type=date.fromisoformat, default=date(2026, 9, 7))
    parser.add_argument("--target-transactions-per-part", type=int, default=4_000_000)
    parser.add_argument("--cutoff-epoch", type=int)
    parser.add_argument("--cutoff-slot", type=int)
    args = parser.parse_args()
    if args.target_transactions_per_part < 100_000:
        raise SystemExit("part target is implausibly small")
    cutoff_slot, cutoff_epoch = (
        (args.cutoff_slot, args.cutoff_epoch)
        if args.cutoff_epoch is not None and args.cutoff_slot is not None
        else finalized_cutoff()
    )
    cutoff_end_exclusive = int(cutoff_epoch) + 1
    cutoff_tag = datetime.fromtimestamp(cutoff_epoch, UTC).strftime("%Y%m%dT%H%M%SZ")
    lower, upper = cohort_bounds(args.first_cohort, args.last_cohort)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(args.db)
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        """
        SELECT g.mint,g.pool,g.migrated_epoch,g.migrated_at_utc,
               COALESCE(s.signatures_seen,0) AS signatures_seen
        FROM graduated_mints g
        LEFT JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
        ORDER BY g.migrated_epoch,g.mint
        """, (lower, upper)
    ).fetchall()
    if not rows:
        raise SystemExit("source cohort universe is empty")
    bucket_rows = connection.execute(
        "SELECT b.mint,b.bucket_start_epoch,b.transaction_count "
        "FROM pool_activity_buckets b JOIN graduated_mints g ON g.mint=b.mint "
        "WHERE g.migrated_epoch>=? AND g.migrated_epoch<? "
        "ORDER BY b.mint,b.bucket_start_epoch", (lower, upper)
    ).fetchall()
    buckets: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for row in bucket_rows:
        buckets[str(row["mint"])].append((int(row["bucket_start_epoch"]), int(row["transaction_count"])))

    zone = ZoneInfo("America/Toronto")
    mint_records: list[dict] = []
    by_cohort: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        migrated = int(row["migrated_epoch"])
        end = min(migrated + 43_200, cutoff_end_exclusive)
        cohort = datetime.fromtimestamp(migrated, zone).date().isoformat()
        segments = split_segments(migrated, end, buckets[str(row["mint"])],
                                  args.target_transactions_per_part)
        record = {
            "mint": str(row["mint"]), "primary_pool": str(row["pool"]),
            "migrated_epoch": migrated, "migrated_at_utc": row["migrated_at_utc"],
            "cohort_local_date": cohort, "end_epoch_exclusive": end,
            "available_seconds": end - migrated, "segments": segments,
            "venue_scope": "stored_primary_pool_only",
            "additional_venue_status": "unresolved_no_normalized_additional_pool_registry",
        }
        mint_records.append(record)
        for segment in segments:
            by_cohort[cohort].append({**segment, "mint": record["mint"], "pool": record["primary_pool"],
                                      "migrated_epoch": migrated})

    expected_counts = {
        "2026-08-25":1274,"2026-08-26":1586,"2026-08-27":1492,"2026-08-28":1416,
        "2026-08-29":1208,"2026-08-30":1105,"2026-08-31":1165,"2026-09-01":1255,
        "2026-09-02":1041,"2026-09-03":1160,"2026-09-04":1055,"2026-09-05":1015,
        "2026-09-06":1016,"2026-09-07":1205,
    }
    actual_counts = {key: len({row["mint"] for row in values}) for key, values in by_cohort.items()}
    if any(actual_counts.get(day) != count for day, count in expected_counts.items()):
        raise RuntimeError(f"recent frozen cohort counts changed: {actual_counts}")

    parts: list[dict] = []
    window_rows: list[tuple] = []
    for cohort in sorted(by_cohort, reverse=True):
        cohort_segments = sorted(by_cohort[cohort], key=lambda x: (x["migrated_epoch"], x["mint"], x["start_epoch"]))
        groups: list[list[dict]] = []
        current: list[dict] = []
        weight = 0
        for segment in cohort_segments:
            segment_weight = max(1, int(segment["estimated_transactions"]))
            if current and weight + segment_weight > args.target_transactions_per_part:
                groups.append(current); current = []; weight = 0
            current.append(segment); weight += segment_weight
        if current:
            groups.append(current)
        for ordinal, group in enumerate(groups, 1):
            policy = f"rl_continuous_primary_first12h_{cutoff_tag}_{cohort.replace('-','')}_p{ordinal:03d}"
            estimated = sum(int(row["estimated_transactions"]) for row in group)
            parts.append({
                "ordinal": len(parts) + 1, "cohort_local_date": cohort, "part": ordinal,
                "policy_version": policy, "windows": len(group),
                "distinct_mints": len({row["mint"] for row in group}),
                "estimated_transactions": estimated,
            })
            for segment in group:
                window_rows.append((policy, segment["mint"], segment["pool"], segment["start_epoch"],
                                    segment["start_epoch"], segment["end_epoch_exclusive"],
                                    segment["start_epoch"], "continuous_primary_pool_first_12h",
                                    max(0, int(segment["estimated_transactions"])), 2_147_483_647, 100))

    with connection:
        connection.executemany(
            """
            INSERT INTO enrichment_windows(
              policy_version,mint,pool,campaign_ordinal,trigger_epoch,start_epoch,
              end_epoch_exclusive,decision_eligible_epoch,selection_reason,
              estimated_transactions,max_transactions,priority)
            VALUES (?,?,?,NULL,?,?,?,?,?,?,?,?)
            """, window_rows
        )
    # Exact interval invariant across all parts: adjacent segments, no gaps or overlap.
    planned = connection.execute(
        "SELECT mint,start_epoch,end_epoch_exclusive FROM enrichment_windows "
        "WHERE policy_version LIKE ? ORDER BY mint,start_epoch", (f"rl_continuous_primary_first12h_{cutoff_tag}_%",)
    ).fetchall()
    grouped: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for row in planned:
        grouped[str(row["mint"])].append((int(row["start_epoch"]), int(row["end_epoch_exclusive"])))
    expected = {row["mint"]: (row["migrated_epoch"], row["end_epoch_exclusive"]) for row in mint_records}
    for mint, intervals in grouped.items():
        if intervals[0][0] != expected[mint][0] or intervals[-1][1] != expected[mint][1]:
            raise RuntimeError(f"outer interval mismatch for {mint}")
        if any(left[1] != right[0] for left, right in zip(intervals, intervals[1:])):
            raise RuntimeError(f"gap or overlap for {mint}")
    if set(grouped) != set(expected):
        raise RuntimeError("planned mint set differs from frozen universe")
    connection.close()

    identity = "\n".join(f"{r['mint']}|{r['primary_pool']}|{r['migrated_epoch']}" for r in mint_records)
    manifest = {
        "version": "continuous-primary-first12h-plan-v1",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "source_policy": SOURCE_POLICY,
        "cohort_first": args.first_cohort.isoformat(), "cohort_last": args.last_cohort.isoformat(),
        "mints": len(mint_records), "cohort_counts": actual_counts,
        "cutoff_finalized_slot": cutoff_slot, "cutoff_epoch": cutoff_epoch,
        "cutoff_utc": datetime.fromtimestamp(cutoff_epoch, UTC).isoformat(),
        "population_rule": "Every graduated_mints record in local cohorts Aug 4-Sep 7; the Aug 25-Sep 7 subset exactly matches all 16,993 rl_curve_source_v1 mints.",
        "interval_rule": "[graduation, min(graduation + 43200 seconds, finalized cutoff + 1 second))",
        "maximum_seconds_per_mint": 43_200,
        "target_transactions_per_staged_part": args.target_transactions_per_part,
        "parts": parts, "part_count": len(parts), "windows": len(window_rows),
        "source_universe_sha256": hashlib.sha256(identity.encode()).hexdigest(),
        "reuse_decision": "No cross-policy page reuse: existing information windows are fragmented and HSP3 pagination chains are window-ID bound; safe full interval refetch selected.",
        "venue_scope": {
            "covered": "stored primary pool in graduated_mints",
            "not_claimed": "all token venues",
            "additional_known_pool_resolution": "bounded local registry review found no normalized additional-pool registry",
            "unresolved_mints": len(mint_records),
        },
        "mints_detail": mint_records,
    }
    atomic_json(args.output_dir / "plan.json", manifest)
    atomic_json(args.output_dir / "parts.json", {"version":"continuous-first12h-parts-v1", "parts":parts})
    atomic_json(args.output_dir / "venue_coverage.json", manifest["venue_scope"])
    print(json.dumps({"mints":len(mint_records),"windows":len(window_rows),"parts":len(parts),
                      "cutoff_utc":manifest["cutoff_utc"],"cohort_counts":actual_counts}, sort_keys=True))


if __name__ == "__main__":
    main()
