#!/usr/bin/env python3
"""Read-only structural validation for the ML universe and activity campaigns.

This command performs no RPC calls and never mutates the SQLite database. It
reports integrity failures, suspicious campaign shapes, and deterministic
boundary samples for later inspection.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from backfill_daily import day_window, descending_dates
from cluster_campaigns import ALGORITHM_VERSION


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")


@dataclass(frozen=True)
class FindingSet:
    count: int
    samples: list[dict[str, Any]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument(
        "--start-date",
        type=date.fromisoformat,
        required=True,
        help="Newest local date, matching the historical backfill convention.",
    )
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--algorithm-version", default=ALGORITHM_VERSION)
    parser.add_argument("--sample-limit", type=int, default=25)
    parser.add_argument("--boundary-context-buckets", type=int, default=3)
    parser.add_argument("--long-campaign-hours", type=float, default=12.0)
    parser.add_argument("--sparse-campaign-hours", type=float, default=2.0)
    parser.add_argument("--sparse-density", type=float, default=0.25)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--fail-on-errors",
        action="store_true",
        help="Exit nonzero when structural errors are present.",
    )
    return parser.parse_args()


def readonly_connection(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise SystemExit(f"ML database does not exist: {path}")
    conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def rows_as_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def finding(
    conn: sqlite3.Connection,
    count_sql: str,
    sample_sql: str,
    params: tuple[Any, ...],
    sample_limit: int,
) -> FindingSet:
    count = int(conn.execute(count_sql, params).fetchone()[0])
    samples = rows_as_dicts(conn.execute(sample_sql, (*params, sample_limit)))
    return FindingSet(count=count, samples=samples)


def finding_from_query(
    conn: sqlite3.Connection,
    query: str,
    params: tuple[Any, ...],
    sample_limit: int,
) -> FindingSet:
    count = int(conn.execute(f"SELECT COUNT(*) FROM ({query})", params).fetchone()[0])
    samples = rows_as_dicts(conn.execute(f"{query} LIMIT ?", (*params, sample_limit)))
    return FindingSet(count=count, samples=samples)


def table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def boundary_samples(
    conn: sqlite3.Connection,
    start_epoch: int,
    end_epoch: int,
    algorithm_version: str,
    sample_limit: int,
    context_buckets: int,
) -> list[dict[str, Any]]:
    boundaries = conn.execute(
        """
        SELECT c.mint, c.pool, c.campaign_ordinal, c.start_epoch,
               c.preceding_gap_seconds, c.split_reason, c.transaction_count,
               c.peak_bucket_transactions
        FROM activity_campaigns c
        JOIN graduated_mints g ON g.mint=c.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND c.algorithm_version=? AND c.campaign_ordinal>1
        ORDER BY
          CASE c.split_reason WHEN 'valley_reactivation' THEN 0 ELSE 1 END,
          COALESCE(c.preceding_gap_seconds, 0) ASC,
          c.transaction_count DESC,
          c.mint ASC,
          c.campaign_ordinal ASC
        LIMIT ?
        """,
        (start_epoch, end_epoch, algorithm_version, sample_limit),
    ).fetchall()
    result: list[dict[str, Any]] = []
    seconds = context_buckets * 300
    for row in boundaries:
        item = dict(row)
        item["suggested_decode_start_epoch"] = row["start_epoch"] - 300
        item["context"] = rows_as_dicts(
            conn.execute(
                """
                SELECT bucket_start_epoch, transaction_count,
                       successful_count, failed_count, min_slot, max_slot
                FROM pool_activity_buckets
                WHERE mint=? AND bucket_seconds=300
                  AND bucket_start_epoch>=? AND bucket_start_epoch<=?
                ORDER BY bucket_start_epoch
                """,
                (row["mint"], row["start_epoch"] - seconds, row["start_epoch"] + seconds),
            )
        )
        result.append(item)
    return result


def main() -> int:
    args = parse_args()
    if args.days < 1:
        raise SystemExit("days must be positive")
    if args.sample_limit < 1 or args.sample_limit > 1000:
        raise SystemExit("sample-limit must be between 1 and 1000")
    if args.boundary_context_buckets < 1 or args.boundary_context_buckets > 24:
        raise SystemExit("boundary-context-buckets must be between 1 and 24")
    if not 0 < args.sparse_density <= 1:
        raise SystemExit("sparse-density must be in (0, 1]")

    windows = [
        day_window(value, args.timezone)
        for value in descending_dates(args.start_date, args.days)
    ]
    start_epoch = min(window.start_epoch for window in windows)
    end_epoch = max(window.end_epoch_exclusive for window in windows)
    expected_dates = [window.local_date.isoformat() for window in windows]

    conn = readonly_connection(args.ml_db)
    required_tables = {
        "graduated_mints",
        "daily_backfills",
        "pool_activity_scans",
        "pool_activity_buckets",
        "activity_campaigns",
    }
    missing_tables = sorted(required_tables - table_names(conn))
    if missing_tables:
        raise SystemExit(f"missing required tables: {', '.join(missing_tables)}")

    placeholders = ",".join("?" for _ in expected_dates)
    day_rows = rows_as_dicts(
        conn.execute(
            f"""
            SELECT local_date, timezone_name, migration_status, activity_status,
                   migrations_found, activity_pools_complete, migration_pages,
                   activity_pages, last_error
            FROM daily_backfills
            WHERE timezone_name=? AND local_date IN ({placeholders})
            ORDER BY local_date
            """,
            (args.timezone, *expected_dates),
        )
    )
    rows_by_date = {row["local_date"]: row for row in day_rows}
    missing_days = [value for value in expected_dates if value not in rows_by_date]
    incomplete_days = [
        row
        for row in day_rows
        if row["migration_status"] != "complete" or row["activity_status"] != "complete"
    ]

    scope = (start_epoch, end_epoch)
    errors: dict[str, FindingSet] = {}
    warnings: dict[str, FindingSet] = {}

    errors["graduates_missing_scan"] = finding(
        conn,
        """
        SELECT COUNT(*) FROM graduated_mints g
        LEFT JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<? AND s.mint IS NULL
        """,
        """
        SELECT g.mint, g.pool, g.migrated_epoch FROM graduated_mints g
        LEFT JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<? AND s.mint IS NULL
        ORDER BY g.migrated_epoch LIMIT ?
        """,
        scope,
        args.sample_limit,
    )
    errors["incomplete_scans"] = finding(
        conn,
        """
        SELECT COUNT(*) FROM graduated_mints g
        JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<? AND s.status!='complete'
        """,
        """
        SELECT g.mint, g.pool, s.status, s.pages, s.signatures_seen, s.last_error
        FROM graduated_mints g JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<? AND s.status!='complete'
        ORDER BY s.pages DESC, g.mint LIMIT ?
        """,
        scope,
        args.sample_limit,
    )
    errors["pool_mismatches"] = finding_from_query(
        conn,
        """
        SELECT g.mint, g.pool AS graduate_pool, s.pool AS scan_pool
        FROM graduated_mints g JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<? AND g.pool!=s.pool
        ORDER BY g.mint
        """,
        scope,
        args.sample_limit,
    )
    errors["duplicate_pool_owners"] = finding_from_query(
        conn,
        """
        SELECT pool, COUNT(DISTINCT mint) AS mint_count,
               GROUP_CONCAT(mint) AS mints
        FROM graduated_mints
        WHERE migrated_epoch>=? AND migrated_epoch<?
        GROUP BY pool HAVING COUNT(DISTINCT mint)>1
        ORDER BY mint_count DESC, pool
        """,
        scope,
        args.sample_limit,
    )
    errors["invalid_scan_bounds"] = finding_from_query(
        conn,
        """
        SELECT g.mint, g.migrated_epoch, s.scan_upper_epoch,
               s.oldest_block_time, s.newest_block_time, s.status
        FROM graduated_mints g JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND (s.scan_upper_epoch<g.migrated_epoch
               OR (s.oldest_block_time IS NOT NULL AND s.newest_block_time IS NOT NULL
                   AND s.oldest_block_time>s.newest_block_time))
        ORDER BY g.mint
        """,
        scope,
        args.sample_limit,
    )
    errors["buckets_outside_scan"] = finding_from_query(
        conn,
        """
        SELECT b.mint, MIN(b.bucket_start_epoch) AS earliest_bucket,
               MAX(b.bucket_start_epoch) AS latest_bucket,
               g.migrated_epoch, s.scan_upper_epoch
        FROM pool_activity_buckets b
        JOIN graduated_mints g ON g.mint=b.mint
        JOIN pool_activity_scans s ON s.mint=b.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
        GROUP BY b.mint
        HAVING earliest_bucket < (g.migrated_epoch / b.bucket_seconds) * b.bucket_seconds
            OR latest_bucket >= s.scan_upper_epoch + b.bucket_seconds
        ORDER BY b.mint
        """,
        scope,
        args.sample_limit,
    )
    errors["invalid_campaign_ranges"] = finding_from_query(
        conn,
        """
        SELECT c.mint, c.campaign_ordinal, c.start_epoch, c.end_epoch,
               c.peak_epoch, c.active_buckets, c.span_seconds
        FROM activity_campaigns c JOIN graduated_mints g ON g.mint=c.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND c.algorithm_version=?
          AND (c.start_epoch>=c.end_epoch OR c.peak_epoch<c.start_epoch
               OR c.peak_epoch>=c.end_epoch OR c.active_buckets<1
               OR c.span_seconds!=c.end_epoch-c.start_epoch)
        ORDER BY c.mint, c.campaign_ordinal
        """,
        (*scope, args.algorithm_version),
        args.sample_limit,
    )
    errors["noncontiguous_ordinals"] = finding_from_query(
        conn,
        """
        SELECT c.mint, MIN(c.campaign_ordinal) AS min_ordinal,
               MAX(c.campaign_ordinal) AS max_ordinal, COUNT(*) AS campaign_count
        FROM activity_campaigns c JOIN graduated_mints g ON g.mint=c.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND c.algorithm_version=?
        GROUP BY c.mint
        HAVING min_ordinal!=1 OR max_ordinal!=campaign_count
        ORDER BY c.mint
        """,
        (*scope, args.algorithm_version),
        args.sample_limit,
    )
    errors["overlapping_campaigns"] = finding_from_query(
        conn,
        """
        WITH ordered AS (
          SELECT c.*, LAG(c.end_epoch) OVER (
            PARTITION BY c.mint, c.algorithm_version ORDER BY c.campaign_ordinal
          ) AS previous_end
          FROM activity_campaigns c
          JOIN graduated_mints g ON g.mint=c.mint
          WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
            AND c.algorithm_version=?
        )
        SELECT mint, campaign_ordinal, previous_end, start_epoch
        FROM ordered WHERE previous_end>start_epoch
        ORDER BY mint, campaign_ordinal
        """,
        (*scope, args.algorithm_version),
        args.sample_limit,
    )
    errors["campaign_bucket_count_mismatches"] = finding_from_query(
        conn,
        """
        SELECT c.mint, c.campaign_ordinal, c.transaction_count AS stored_total,
               COUNT(b.bucket_start_epoch) AS bucket_count,
               COALESCE(SUM(b.transaction_count), 0) AS bucket_total,
               c.active_buckets AS stored_bucket_count
        FROM activity_campaigns c
        JOIN graduated_mints g ON g.mint=c.mint
        LEFT JOIN pool_activity_buckets b
          ON b.mint=c.mint AND b.bucket_seconds=300
         AND b.bucket_start_epoch>=c.start_epoch AND b.bucket_start_epoch<c.end_epoch
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND c.algorithm_version=?
        GROUP BY c.id
        HAVING stored_total!=bucket_total OR stored_bucket_count!=bucket_count
        ORDER BY ABS(stored_total-bucket_total) DESC, c.mint, c.campaign_ordinal
        """,
        (*scope, args.algorithm_version),
        args.sample_limit,
    )

    long_seconds = int(args.long_campaign_hours * 3600)
    sparse_seconds = int(args.sparse_campaign_hours * 3600)
    warnings["long_campaigns"] = finding_from_query(
        conn,
        """
        SELECT c.mint, c.pool, c.campaign_ordinal, c.start_epoch, c.end_epoch,
               c.span_seconds, c.active_buckets, c.transaction_count,
               c.peak_bucket_transactions, c.split_reason
        FROM activity_campaigns c JOIN graduated_mints g ON g.mint=c.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND c.algorithm_version=? AND c.span_seconds>=?
        ORDER BY c.span_seconds DESC, c.transaction_count DESC
        """,
        (*scope, args.algorithm_version, long_seconds),
        args.sample_limit,
    )
    warnings["sparse_campaigns"] = finding_from_query(
        conn,
        """
        SELECT c.mint, c.pool, c.campaign_ordinal, c.start_epoch, c.end_epoch,
               c.span_seconds, c.active_buckets, c.transaction_count,
               ROUND(c.active_buckets * 300.0 / c.span_seconds, 4) AS bucket_density
        FROM activity_campaigns c JOIN graduated_mints g ON g.mint=c.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND c.algorithm_version=? AND c.span_seconds>=?
          AND (c.active_buckets * 300.0 / c.span_seconds)<=?
        ORDER BY bucket_density ASC, c.span_seconds DESC
        """,
        (*scope, args.algorithm_version, sparse_seconds, args.sparse_density),
        args.sample_limit,
    )

    totals = dict(
        conn.execute(
            """
            SELECT
              COUNT(DISTINCT g.mint) AS graduates,
              COUNT(DISTINCT CASE WHEN s.status='complete' THEN g.mint END) AS complete_scans,
              COALESCE(SUM(s.pages), 0) AS signature_pages,
              COALESCE(SUM(s.signatures_seen), 0) AS signatures_seen
            FROM graduated_mints g
            LEFT JOIN pool_activity_scans s ON s.mint=g.mint
            WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
            """,
            scope,
        ).fetchone()
    )
    totals.update(
        dict(
            conn.execute(
                """
                SELECT COUNT(*) AS campaigns,
                       COALESCE(SUM(transaction_count), 0) AS campaign_transactions
                FROM activity_campaigns c JOIN graduated_mints g ON g.mint=c.mint
                WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
                  AND c.algorithm_version=?
                """,
                (*scope, args.algorithm_version),
            ).fetchone()
        )
    )

    report = {
        "validator": "campaign_integrity_v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": str(args.ml_db),
        "read_only": True,
        "helius_credits": 0,
        "scope": {
            "timezone": args.timezone,
            "newest_date": max(expected_dates),
            "oldest_date": min(expected_dates),
            "days": args.days,
            "start_epoch": start_epoch,
            "end_epoch_exclusive": end_epoch,
            "algorithm_version": args.algorithm_version,
        },
        "totals": totals,
        "days": {
            "expected": expected_dates,
            "rows": day_rows,
            "missing": missing_days,
            "incomplete": incomplete_days,
        },
        "errors": {key: asdict(value) for key, value in errors.items()},
        "warnings": {key: asdict(value) for key, value in warnings.items()},
        "boundary_samples": boundary_samples(
            conn,
            start_epoch,
            end_epoch,
            args.algorithm_version,
            args.sample_limit,
            args.boundary_context_buckets,
        ),
    }
    conn.close()

    structural_error_count = (
        len(missing_days)
        + len(incomplete_days)
        + sum(value.count for value in errors.values())
    )
    report["summary"] = {
        "structural_error_count": structural_error_count,
        "warning_count": sum(value.count for value in warnings.values()),
        "status": "pass" if structural_error_count == 0 else "fail",
    }

    encoded = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n")
    print(
        json.dumps(
            {
                "status": report["summary"]["status"],
                "structural_error_count": structural_error_count,
                "warning_count": report["summary"]["warning_count"],
                "totals": totals,
                "output": str(args.output) if args.output else None,
                "helius_credits": 0,
            },
            sort_keys=True,
        )
    )
    if args.fail_on_errors and structural_error_count:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
