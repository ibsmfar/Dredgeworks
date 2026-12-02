#!/usr/bin/env python3
"""Export graduated Pump.fun mints from a local collector migrations table."""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ml_db import connect


def normalize_epoch_seconds(value: int | float | str | None) -> float | None:
    if value is None:
        return None
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return None
    # tolerate milliseconds/microseconds/nanoseconds if a future DB uses them
    if raw > 1_000_000_000_000_000:
        return raw / 1_000_000_000.0
    if raw > 1_000_000_000_000:
        return raw / 1_000.0
    return raw


def ensure_migrations_table(conn: sqlite3.Connection) -> None:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='migrations'"
    ).fetchone()
    if not exists:
        raise SystemExit("migrations table not found in collector DB")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("data/kill_trenches.sqlite"))
    parser.add_argument("--ml-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--since-hours", type=float, default=24.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if not args.db.exists():
        raise SystemExit(f"collector DB not found: {args.db}")

    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.since_hours)
    rows: dict[str, dict[str, object]] = {}

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    ensure_migrations_table(conn)

    query = """
        SELECT
            mint,
            pool,
            bonding_curve,
            quote_mint,
            MIN(event_timestamp) AS migrated_at_raw,
            MIN(slot) AS migrated_slot,
            COUNT(*) AS migration_events
        FROM migrations
        GROUP BY mint, pool, bonding_curve, quote_mint
    """
    for row in conn.execute(query):
        migrated_epoch = normalize_epoch_seconds(row["migrated_at_raw"])
        if migrated_epoch is None:
            continue
        migrated_at = datetime.fromtimestamp(migrated_epoch, tz=timezone.utc)
        if migrated_at < cutoff:
            continue
        mint = row["mint"]
        current = rows.get(mint)
        candidate = {
            "mint": mint,
            "pool": row["pool"],
            "bonding_curve": row["bonding_curve"],
            "quote_mint": row["quote_mint"],
            "migrated_at_utc": migrated_at.isoformat(),
            "migrated_epoch": int(migrated_epoch),
            "migrated_slot": row["migrated_slot"],
            "migration_events": row["migration_events"],
        }
        if current is None or candidate["migrated_epoch"] < current["migrated_epoch"]:
            rows[mint] = candidate

    fieldnames = [
        "mint",
        "pool",
        "bonding_curve",
        "quote_mint",
        "migrated_at_utc",
        "migrated_epoch",
        "migrated_slot",
        "migration_events",
    ]
    sorted_rows = sorted(rows.values(), key=lambda item: item["migrated_epoch"])

    ml_conn = connect(args.ml_db)
    with ml_conn:
        for row in sorted_rows:
            ml_conn.execute(
                """
                INSERT INTO graduated_mints (
                    mint, pool, bonding_curve, quote_mint, migrated_at_utc,
                    migrated_epoch, migrated_slot, migration_events, source, source_db
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'local_migrations', ?)
                ON CONFLICT(mint) DO UPDATE SET
                    pool=excluded.pool,
                    bonding_curve=excluded.bonding_curve,
                    quote_mint=excluded.quote_mint,
                    migrated_at_utc=excluded.migrated_at_utc,
                    migrated_epoch=excluded.migrated_epoch,
                    migrated_slot=excluded.migrated_slot,
                    migration_events=excluded.migration_events,
                    source=excluded.source,
                    source_db=excluded.source_db,
                    updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                """,
                (
                    row["mint"],
                    row["pool"],
                    row["bonding_curve"],
                    row["quote_mint"],
                    row["migrated_at_utc"],
                    row["migrated_epoch"],
                    row["migrated_slot"],
                    row["migration_events"],
                    str(args.db),
                ),
            )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(sorted_rows)

    print(
        f"wrote {len(rows)} graduates since {cutoff.isoformat()} to {args.ml_db}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
