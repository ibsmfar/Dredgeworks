"""Advance each completed recent activity day independently, with no credit cap."""
from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "tools/acquisition"))

import argparse
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

from archive_day_shard import manifest_path, validate_existing
from backfill_daily import day_window


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8,
                        help="Concurrent HTTP fetches; reserve bandwidth for live capture")
    args = parser.parse_args()
    args.state_dir.mkdir(parents=True, exist_ok=True)
    # Distinct policy and spool namespace: old compact v1 pages discarded CPI
    # events required to reconstruct virtual reserves and cannot be relabeled.
    policy = "rl_curve_source_v1"
    scratch = "data/rl_coin_agent_v4/staging/raw_day_shards"
    days = [args.start_date - timedelta(days=index) for index in range(args.days)]
    done: set[date] = set()
    with (args.state_dir / "owner.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status = {"pid": os.getpid(), "policy": policy}

        def publish(**fields):
            status.update(fields)
            status.update(updated_at_utc=datetime.now(timezone.utc).isoformat(),
                          completed=[value.isoformat() for value in sorted(done)])
            temporary = args.state_dir / "status.json.tmp"
            temporary.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n")
            temporary.replace(args.state_dir / "status.json")

        def run(stage, process_date, arguments):
            log = args.state_dir / f"{process_date}-{stage}.log"
            with log.open("a") as output:
                child = subprocess.Popen([sys.executable, "-u", *arguments], stdout=output, stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        publish(state=stage, date=str(process_date), child_pid=child.pid, log=str(log))
                        time.sleep(10)
                except BaseException:
                    child.terminate()
                    child.wait(timeout=15)
                    raise
            if child.returncode:
                publish(state="failed", child_pid=None, exit_code=child.returncode, log=str(log))
                raise RuntimeError(f"{process_date} {stage} failed; inspect {log}")

        while len(done) < len(days):
            if not (args.archive_root / ".ml_archive_root.json").is_file():
                publish(state="waiting_for_mount", child_pid=None)
                time.sleep(30)
                continue
            if shutil.disk_usage(".").free < 30 * 1024 ** 3:
                publish(state="waiting_for_disk_space", child_pid=None)
                time.sleep(30)
                continue
            selected = None
            for process_date in days:
                if process_date in done:
                    continue
                if manifest_path(args.archive_root, policy, process_date).is_file():
                    validate_existing(args.archive_root, policy, process_date, deep=False)
                    done.add(process_date)
                    continue
                bounds = day_window(process_date, "America/Toronto")
                with sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True) as connection:
                    migration = connection.execute("SELECT migration_status FROM daily_backfills WHERE local_date=?",
                                                   (str(process_date),)).fetchone()
                    remaining = connection.execute(
                        "SELECT count(*) FROM graduated_mints g LEFT JOIN pool_activity_scans s ON s.mint=g.mint "
                        "WHERE g.migrated_epoch>=? AND g.migrated_epoch<? AND COALESCE(s.status,'missing')!='complete'",
                        (bounds.start_epoch, bounds.end_epoch_exclusive),
                    ).fetchone()[0]
                if migration and migration[0] == "complete" and remaining == 0:
                    selected = process_date
                    break
            if selected is None:
                publish(state="waiting_for_activity_scans", child_pid=None)
                if len(done) < len(days):
                    time.sleep(30)
                continue
            day_text = selected.isoformat()
            marker = args.state_dir / f"{selected}.planned"
            if not marker.exists():
                run("planning", selected, ["ml_pipeline/plan_enrichment_windows.py", "--ml-db", str(args.db),
                    "--start-date", day_text, "--days", "1", "--policy-version", policy,
                    "--workers", "8", "--write-plan"])
                marker.touch()
            run("fetching", selected, ["ml_pipeline/spool_enrichment_sharded.py", "--ml-db", str(args.db),
                "--spool-dir", scratch, "--policy-version", policy, "--start-date", day_text, "--days", "1",
                "--workers", str(args.workers), "--compression-workers", "8", "--queue-pages", "128",
                "--commit-pages", "32", "--commit-interval-seconds", "0.5", "--timeout", "30", "--retries", "5",
                "--execute"])
            run("archiving", selected, ["ml_pipeline/archive_day_shard.py", "--ml-db", str(args.db),
                "--scratch-dir", scratch, "--archive-root", str(args.archive_root), "--policy-version", policy,
                "--date", day_text, "--payload-projection", "helius-full-transaction-v1", "--delete-source"])
            done.add(selected)
        publish(state="complete", child_pid=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
