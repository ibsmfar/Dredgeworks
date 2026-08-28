#!/usr/bin/env python3
"""Prepare a deterministic full-vs-selective enrichment audit cohort.

This command is local-only.  It selects graduates without using future price
outcomes, writes one complete observed-history window per selected mint under a
separate audit policy, and records a manifest with the projected Helius cost.
It never performs RPC calls.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from backfill_daily import day_window
from ml_db import connect


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_MANIFEST_DIR = Path("data/ml_universe/audit_manifests")
PAGE_LIMIT = 100
RPC_CREDITS_PER_REQUEST = 50


@dataclass(frozen=True)
class Candidate:
    mint: str
    pool: str
    migrated_epoch: int
    first_bucket_epoch: int
    last_bucket_epoch: int
    total_transactions: int
    selective_transactions: int
    selective_windows: int
    activity_stratum: str

    @property
    def estimated_full_credits(self) -> int:
        return math.ceil(self.total_transactions / PAGE_LIMIT) * RPC_CREDITS_PER_REQUEST


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--selective-policy", default="causal_enrichment_v4_information")
    parser.add_argument("--audit-policy")
    parser.add_argument("--per-stratum", type=int, default=3)
    parser.add_argument("--seed", default="paired-audit-v1")
    parser.add_argument("--credit-baseline", type=int, required=True)
    parser.add_argument("--max-estimated-credits", type=int, default=5_000_000)
    parser.add_argument("--manifest-dir", type=Path, default=DEFAULT_MANIFEST_DIR)
    parser.add_argument("--write-plan", action="store_true")
    return parser.parse_args()


def activity_stratum(transactions: int) -> str:
    if transactions <= 1_000:
        return "tiny_le_1k"
    if transactions <= 10_000:
        return "low_1k_10k"
    if transactions <= 100_000:
        return "medium_10k_100k"
    if transactions <= 1_000_000:
        return "high_100k_1m"
    return "extreme_gt_1m"


def deterministic_key(seed: str, mint: str) -> str:
    return hashlib.sha256(f"{seed}:{mint}".encode()).hexdigest()


def load_candidates(
    conn: sqlite3.Connection,
    lower: int,
    upper: int,
    selective_policy: str,
) -> list[Candidate]:
    rows = conn.execute(
        """
        WITH activity AS (
            SELECT mint, MIN(bucket_start_epoch) AS first_bucket_epoch,
                   MAX(bucket_start_epoch) AS last_bucket_epoch,
                   SUM(transaction_count) AS total_transactions
            FROM pool_activity_buckets
            WHERE bucket_seconds=300
            GROUP BY mint
        ), selective AS (
            SELECT mint, COUNT(*) AS selective_windows,
                   SUM(estimated_transactions) AS selective_transactions
            FROM enrichment_windows
            WHERE policy_version=?
            GROUP BY mint
        )
        SELECT g.mint,g.pool,g.migrated_epoch,
               COALESCE(a.first_bucket_epoch,g.migrated_epoch) AS first_bucket_epoch,
               COALESCE(a.last_bucket_epoch,g.migrated_epoch) AS last_bucket_epoch,
               COALESCE(a.total_transactions,0) AS total_transactions,
               COALESCE(s.selective_transactions,0) AS selective_transactions,
               COALESCE(s.selective_windows,0) AS selective_windows
        FROM graduated_mints g
        LEFT JOIN activity a ON a.mint=g.mint
        LEFT JOIN selective s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
        ORDER BY g.mint
        """,
        (selective_policy, lower, upper),
    ).fetchall()
    return [
        Candidate(
            mint=str(row["mint"]),
            pool=str(row["pool"]),
            migrated_epoch=int(row["migrated_epoch"]),
            first_bucket_epoch=int(row["first_bucket_epoch"]),
            last_bucket_epoch=int(row["last_bucket_epoch"]),
            total_transactions=int(row["total_transactions"]),
            selective_transactions=int(row["selective_transactions"]),
            selective_windows=int(row["selective_windows"]),
            activity_stratum=activity_stratum(int(row["total_transactions"])),
        )
        for row in rows
        if int(row["total_transactions"]) > 0
    ]


def select_cohort(candidates: list[Candidate], per_stratum: int, seed: str) -> list[Candidate]:
    if per_stratum <= 0:
        raise ValueError("per_stratum must be positive")
    by_stratum: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        by_stratum.setdefault(candidate.activity_stratum, []).append(candidate)
    selected: dict[str, Candidate] = {}
    for stratum, members in sorted(by_stratum.items()):
        ordered = sorted(members, key=lambda row: deterministic_key(f"{seed}:{stratum}", row.mint))
        for candidate in ordered[:per_stratum]:
            selected[candidate.mint] = candidate
    # Always cover the transaction-density outlier. This is based only on the
    # causal activity map, never on subsequent profitability or price outcome.
    if candidates:
        maximum = max(candidates, key=lambda row: (row.total_transactions, row.mint))
        selected[maximum.mint] = maximum
    return sorted(selected.values(), key=lambda row: (row.activity_stratum, row.mint))


def write_audit_windows(
    conn: sqlite3.Connection,
    audit_policy: str,
    cohort: list[Candidate],
) -> None:
    existing = conn.execute(
        "SELECT COUNT(*) FROM enrichment_window_scans s "
        "JOIN enrichment_windows w ON w.id=s.window_id WHERE w.policy_version=?",
        (audit_policy,),
    ).fetchone()[0]
    if existing:
        raise RuntimeError(f"audit policy already has scan state: {audit_policy}")
    with conn:
        conn.execute("DELETE FROM enrichment_windows WHERE policy_version=?", (audit_policy,))
        conn.executemany(
            """
            INSERT INTO enrichment_windows(
                policy_version,mint,pool,campaign_ordinal,trigger_epoch,
                start_epoch,end_epoch_exclusive,decision_eligible_epoch,
                selection_reason,estimated_transactions,max_transactions,priority,status
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            [
                (
                    audit_policy,
                    row.mint,
                    row.pool,
                    None,
                    row.migrated_epoch,
                    row.migrated_epoch,
                    max(row.migrated_epoch + 1, row.last_bucket_epoch + 300),
                    row.migrated_epoch,
                    "paired_audit_full_observed_history",
                    row.total_transactions,
                    max(1, row.total_transactions),
                    1000,
                    "planned",
                )
                for row in cohort
            ],
        )


def main() -> int:
    args = parse_args()
    audit_policy = args.audit_policy or f"paired_audit_full_v1_{args.date:%Y%m%d}"
    window = day_window(args.date, args.timezone)
    conn = connect(args.ml_db)
    candidates = load_candidates(
        conn, window.start_epoch, window.end_epoch_exclusive, args.selective_policy
    )
    if not candidates:
        raise SystemExit("no graduates with activity found for requested date")
    missing_selective = sum(row.selective_windows == 0 for row in candidates)
    if missing_selective:
        raise SystemExit(
            f"selective policy is incomplete: {missing_selective} graduates have no windows"
        )
    cohort = select_cohort(candidates, args.per_stratum, args.seed)
    estimated_credits = sum(row.estimated_full_credits for row in cohort)
    if estimated_credits > args.max_estimated_credits:
        raise SystemExit(
            f"estimated audit cost {estimated_credits:,} exceeds cap "
            f"{args.max_estimated_credits:,}; change cohort or cap explicitly"
        )
    if args.write_plan:
        write_audit_windows(conn, audit_policy, cohort)
    conn.close()

    manifest: dict[str, Any] = {
        "version": "paired-enrichment-audit-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "date": args.date.isoformat(),
        "timezone": args.timezone,
        "credit_baseline": args.credit_baseline,
        "selective_policy": args.selective_policy,
        "audit_policy": audit_policy,
        "selection": {
            "method": "deterministic_activity_stratified_plus_max_density_anchor",
            "seed": args.seed,
            "per_stratum": args.per_stratum,
            "uses_price_or_outcome": False,
        },
        "population_coins": len(candidates),
        "cohort_coins": len(cohort),
        "estimated_full_transactions": sum(row.total_transactions for row in cohort),
        "estimated_selective_transactions": sum(row.selective_transactions for row in cohort),
        "estimated_full_helius_credits": estimated_credits,
        "estimated_credit_cap": args.max_estimated_credits,
        "written": bool(args.write_plan),
        "cohort": [
            {
                **asdict(row),
                "estimated_full_credits": row.estimated_full_credits,
                "estimated_selective_fraction": (
                    row.selective_transactions / row.total_transactions
                    if row.total_transactions
                    else 0.0
                ),
            }
            for row in cohort
        ],
    }
    args.manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.manifest_dir / f"{audit_policy}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({**manifest, "manifest": str(manifest_path)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
