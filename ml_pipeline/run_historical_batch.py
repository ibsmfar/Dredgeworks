#!/usr/bin/env python3
"""Run a resumable multi-day migration/activity/campaign backfill.

The underlying daily backfill processes ``start_date`` newest-first. This
orchestrator records the exact local dates in a job manifest, performs the
normal capped scan, clusters its results, drains deferred pools from their
checkpoints, and clusters once more after all activity is complete.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time as time_module
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT_DIR / "data/ml_universe/universe.sqlite"
DEFAULT_JOBS_DIR = PROJECT_DIR / "data/ml_universe/jobs"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run discovery, lifetime activity, campaign clustering, and all "
            "deferred activity for an exact local-date range."
        )
    )
    parser.add_argument("--job-name", required=True)
    parser.add_argument(
        "--start-date",
        required=True,
        help="newest local date, YYYY-MM-DD; --days walks backward",
    )
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--deferred-workers", type=int, default=8)
    parser.add_argument("--cluster-workers", type=int, default=6)
    parser.add_argument("--initial-page-budget", type=int, default=500)
    parser.add_argument("--deferred-page-budget", type=int, default=5000)
    parser.add_argument("--max-deferred-rounds", type=int, default=100)
    parser.add_argument("--day-recovery-rounds", type=int, default=2)
    parser.add_argument("--stage-retries", type=int, default=8)
    parser.add_argument("--retry-delay-seconds", type=float, default=30.0)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def local_dates(newest: date, days: int) -> list[date]:
    if days <= 0:
        raise ValueError("--days must be positive")
    return [newest - timedelta(days=offset) for offset in range(days)]


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def date_epoch_bounds(dates: list[date], timezone_name: str) -> tuple[int, int]:
    tz = ZoneInfo(timezone_name)
    oldest = min(dates)
    newest = max(dates)
    start = datetime.combine(oldest, time.min, tzinfo=tz)
    end = datetime.combine(newest + timedelta(days=1), time.min, tzinfo=tz)
    return int(start.timestamp()), int(end.timestamp())


def deferred_snapshot(
    db_path: Path, dates: list[date], timezone_name: str
) -> dict[str, int]:
    start_epoch, end_epoch = date_epoch_bounds(dates, timezone_name)
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS pools,
                COALESCE(SUM(s.pages), 0) AS pages,
                COALESCE(SUM(s.signatures_seen), 0) AS signatures
            FROM graduated_mints g
            JOIN pool_activity_scans s USING(mint)
            WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
              AND s.status='deferred_active'
            """,
            (start_epoch, end_epoch),
        ).fetchone()
        return {"pools": int(row[0]), "pages": int(row[1]), "signatures": int(row[2])}
    finally:
        conn.close()


def incomplete_activity_snapshot(
    db_path: Path, dates: list[date], timezone_name: str
) -> dict[str, int]:
    start_epoch, end_epoch = date_epoch_bounds(dates, timezone_name)
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN s.status IS NULL THEN 1 ELSE 0 END) AS unscanned,
                SUM(CASE WHEN s.status='deferred_active' THEN 1 ELSE 0 END) AS deferred,
                SUM(CASE WHEN s.status='error' THEN 1 ELSE 0 END) AS errors,
                SUM(CASE WHEN s.status IN ('pending','running') THEN 1 ELSE 0 END) AS interrupted,
                COALESCE(SUM(s.pages), 0) AS pages,
                COALESCE(SUM(s.signatures_seen), 0) AS signatures
            FROM graduated_mints g
            LEFT JOIN pool_activity_scans s USING(mint)
            WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
              AND (s.status IS NULL OR s.status != 'complete')
            """,
            (start_epoch, end_epoch),
        ).fetchone()
        values = {
            "unscanned": int(row[0] or 0),
            "deferred": int(row[1] or 0),
            "errors": int(row[2] or 0),
            "interrupted": int(row[3] or 0),
            "pages": int(row[4] or 0),
            "signatures": int(row[5] or 0),
        }
        values["pools"] = sum(
            values[key] for key in ("unscanned", "deferred", "errors", "interrupted")
        )
        return values
    finally:
        conn.close()


def daily_snapshot(
    db_path: Path, dates: list[date], timezone_name: str
) -> list[dict[str, Any]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        placeholders = ",".join("?" for _ in dates)
        rows = conn.execute(
            f"""
            SELECT local_date, migration_status, migrations_found,
                   migration_rpc_credits, activity_status,
                   activity_pools_complete, activity_pages,
                   activity_rpc_credits
            FROM daily_backfills
            WHERE timezone_name=? AND local_date IN ({placeholders})
            ORDER BY local_date
            """,
            [timezone_name, *(d.isoformat() for d in dates)],
        ).fetchall()
        by_date = {row["local_date"]: dict(row) for row in rows}
        return [
            by_date.get(
                d.isoformat(),
                {
                    "local_date": d.isoformat(),
                    "migration_status": "not_started",
                    "activity_status": "not_started",
                },
            )
            for d in sorted(dates)
        ]
    finally:
        conn.close()


def run_command(
    command: list[str],
    log_path: Path,
    *,
    attempts: int,
    retry_delay_seconds: float,
) -> None:
    if attempts <= 0:
        raise ValueError("command attempts must be positive")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as log:
        for attempt in range(1, attempts + 1):
            log.write(
                f"\n[{utc_now()}] attempt {attempt}/{attempts}: "
                f"$ {' '.join(command)}\n"
            )
            log.flush()
            try:
                subprocess.run(
                    command,
                    cwd=PROJECT_DIR,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                )
                return
            except subprocess.CalledProcessError:
                if attempt == attempts:
                    raise
                log.write(
                    f"[{utc_now()}] command failed; retrying in "
                    f"{retry_delay_seconds:g}s\n"
                )
                log.flush()
                time_module.sleep(retry_delay_seconds)


def backfill_command(
    args: argparse.Namespace,
    *,
    deferred: bool,
    start_date: str | None = None,
    days: int | None = None,
) -> list[str]:
    command = [
        str(PROJECT_DIR / "ml_pipeline/run_daily_backfill.sh"),
        "--ml-db",
        str(args.ml_db),
        "--timezone",
        args.timezone,
        "--start-date",
        start_date or args.start_date,
        "--days",
        str(days if days is not None else args.days),
        "--phase",
        "activity" if deferred else "all",
        "--workers",
        str(args.deferred_workers if deferred else args.workers),
        "--max-signature-pages-per-pool",
        str(args.deferred_page_budget if deferred else args.initial_page_budget),
        "--execute",
    ]
    if deferred:
        command.append("--resume-deferred")
    return command


def cluster_command(args: argparse.Namespace) -> list[str]:
    return [
        sys.executable,
        str(PROJECT_DIR / "ml_pipeline/cluster_campaigns.py"),
        "--ml-db",
        str(args.ml_db),
        "--timezone",
        args.timezone,
        "--start-date",
        args.start_date,
        "--days",
        str(args.days),
        "--workers",
        str(args.cluster_workers),
    ]


def main() -> int:
    args = parse_args()
    newest = date.fromisoformat(args.start_date)
    dates = local_dates(newest, args.days)
    manifest_path = DEFAULT_JOBS_DIR / f"{args.job_name}.json"
    log_path = DEFAULT_JOBS_DIR / f"{args.job_name}.log"
    plan = {
        "job_name": args.job_name,
        "timezone": args.timezone,
        "newest_date": max(dates).isoformat(),
        "oldest_date": min(dates).isoformat(),
        "dates": [d.isoformat() for d in sorted(dates)],
        "days": len(dates),
        "ml_db": str(args.ml_db),
        "initial_workers": args.workers,
        "deferred_workers": args.deferred_workers,
        "initial_page_budget": args.initial_page_budget,
        "deferred_page_budget": args.deferred_page_budget,
        "day_recovery_rounds": args.day_recovery_rounds,
        "stage_retries": args.stage_retries,
        "retry_delay_seconds": args.retry_delay_seconds,
        "manifest": str(manifest_path),
        "log": str(log_path),
    }
    if not args.execute:
        print(json.dumps({"dry_run": True, **plan}, indent=2))
        return 0

    state: dict[str, Any] = {
        **plan,
        "status": "running",
        "phase": "base_backfill",
        "started_at_utc": utc_now(),
        "updated_at_utc": utc_now(),
        "deferred_rounds": [],
        "day_runs": {},
    }
    atomic_write_json(manifest_path, state)
    try:
        # Process each date independently. A persistent provider failure on one
        # date must not prevent later dates from being collected.
        pending_dates = list(dates)
        for recovery_round in range(args.day_recovery_rounds + 1):
            if not pending_dates:
                break
            next_pending: list[date] = []
            for current_date in pending_dates:
                day_key = current_date.isoformat()
                state.update(
                    phase="base_backfill",
                    current_date=day_key,
                    base_recovery_round=recovery_round,
                    updated_at_utc=utc_now(),
                )
                atomic_write_json(manifest_path, state)
                try:
                    run_command(
                        backfill_command(
                            args,
                            deferred=False,
                            start_date=day_key,
                            days=1,
                        ),
                        log_path,
                        attempts=args.stage_retries,
                        retry_delay_seconds=args.retry_delay_seconds,
                    )
                    result = {"status": "complete", "updated_at_utc": utc_now()}
                except Exception as exc:
                    result = {
                        "status": "error",
                        "error": str(exc),
                        "updated_at_utc": utc_now(),
                    }
                    next_pending.append(current_date)
                state["day_runs"][day_key] = result
                state["daily"] = daily_snapshot(args.ml_db, dates, args.timezone)
                state["updated_at_utc"] = utc_now()
                atomic_write_json(manifest_path, state)
            pending_dates = next_pending

        state["base_failures"] = [d.isoformat() for d in pending_dates]
        state.update(
            phase="initial_clustering",
            current_date=None,
            daily=daily_snapshot(args.ml_db, dates, args.timezone),
            updated_at_utc=utc_now(),
        )
        atomic_write_json(manifest_path, state)

        try:
            run_command(
                cluster_command(args),
                log_path,
                attempts=args.stage_retries,
                retry_delay_seconds=args.retry_delay_seconds,
            )
            state["initial_clustering"] = {"status": "complete"}
        except Exception as exc:
            state["initial_clustering"] = {"status": "error", "error": str(exc)}
        atomic_write_json(manifest_path, state)

        # Revisit every incomplete pool, including interrupted and error rows,
        # rather than only pools explicitly marked deferred_active.
        previous = incomplete_activity_snapshot(args.ml_db, dates, args.timezone)
        for round_number in range(1, args.max_deferred_rounds + 1):
            if previous["pools"] == 0:
                break
            round_errors: list[dict[str, str]] = []
            state.update(
                phase="activity_recovery",
                current_date=None,
                updated_at_utc=utc_now(),
            )
            atomic_write_json(manifest_path, state)
            try:
                run_command(
                    backfill_command(args, deferred=True),
                    log_path,
                    attempts=args.stage_retries,
                    retry_delay_seconds=args.retry_delay_seconds,
                )
            except Exception as exc:
                round_errors.append({"date": "all", "error": str(exc)})
            current = incomplete_activity_snapshot(args.ml_db, dates, args.timezone)
            state["deferred_rounds"].append(
                {
                    "round": round_number,
                    "before": previous,
                    "after": current,
                    "errors": round_errors,
                }
            )
            state["updated_at_utc"] = utc_now()
            atomic_write_json(manifest_path, state)
            if current["pools"] and current == previous:
                state["stalled_activity"] = current
                break
            previous = current
        else:
            state["activity_round_limit_reached"] = True

        state.update(
            phase="final_clustering", current_date=None, updated_at_utc=utc_now()
        )
        atomic_write_json(manifest_path, state)
        try:
            run_command(
                cluster_command(args),
                log_path,
                attempts=args.stage_retries,
                retry_delay_seconds=args.retry_delay_seconds,
            )
            state["final_clustering"] = {"status": "complete"}
        except Exception as exc:
            state["final_clustering"] = {"status": "error", "error": str(exc)}

        final_daily = daily_snapshot(args.ml_db, dates, args.timezone)
        remaining = incomplete_activity_snapshot(args.ml_db, dates, args.timezone)
        issues: list[dict[str, Any]] = []
        migration_failures = [
            row["local_date"]
            for row in final_daily
            if row.get("migration_status") != "complete"
        ]
        if migration_failures:
            issues.append({"migration_days_incomplete": migration_failures})
        if remaining["pools"]:
            issues.append({"activity_incomplete": remaining})
        if state.get("final_clustering", {}).get("status") != "complete":
            issues.append({"final_clustering": state.get("final_clustering")})

        final_status = "complete" if not issues else "partial"
        state.update(
            status=final_status,
            phase=final_status,
            completed_at_utc=utc_now(),
            updated_at_utc=utc_now(),
            activity_remaining=remaining,
            deferred_remaining=deferred_snapshot(args.ml_db, dates, args.timezone),
            daily=final_daily,
            issues=issues,
        )
        atomic_write_json(manifest_path, state)
        print(json.dumps(state, indent=2))
        return 0
    except Exception as exc:
        state.update(
            status="error",
            error=str(exc),
            updated_at_utc=utc_now(),
            daily=daily_snapshot(args.ml_db, dates, args.timezone),
        )
        atomic_write_json(manifest_path, state)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
