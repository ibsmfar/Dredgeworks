"""Repair unresolved historical campaigns; a fetch horizon is never a terminal."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from .corpus_queue import atomic_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dates", type=date.fromisoformat, nargs="+", required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    if not 1 <= args.workers <= 32:
        raise ValueError("workers must be 1..32")
    root = Path("data/rl_coin_agent_v3/historical")
    archive = Path("/Volumes/Seagate Backup Plus Drive/ML")
    scratch = "data/rl_coin_agent_v2/historical/staging/raw_day_shards"
    policy = "rl_campaign_extension_12h_v1"
    dates = [day.isoformat() for day in args.dates]
    if len(set(dates)) != len(dates) or any(day >= "2026-08-24" for day in dates):
        raise ValueError("this queue owns old-day repairs before August 24 only")
    args.state_dir.mkdir(parents=True, exist_ok=True)
    with (args.state_dir / "owner.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status = {"pid": os.getpid(), "dates": dates, "workers": args.workers,
                  "horizon_seconds": 43200, "completed": []}

        def publish(**values):
            status.update(values, updated_at_utc=datetime.now(timezone.utc).isoformat())
            atomic_json(args.state_dir / "status.json", status)

        def run(day, stage, command):
            log = args.state_dir / f"{day}-{stage}.log"
            with log.open("a") as output:
                output.write(f"\nSTART {datetime.now(timezone.utc).isoformat()}\n")
                output.flush()
                child = subprocess.Popen([sys.executable, "-u", *command], stdout=output,
                                         stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        publish(state=stage, date=day, child_pid=child.pid, log=str(log),
                                log_bytes=log.stat().st_size)
                        time.sleep(10)
                except BaseException:
                    child.terminate()
                    child.wait(timeout=60)
                    raise
            if child.returncode:
                publish(state="needs_triage", child_pid=None, exit_code=child.returncode)
                raise RuntimeError(f"{day} {stage} failed; inspect {log}")

        for day in dates:
            source = root / "materialization" / f"{day}.json"
            plan = root / f"extension_12h_{day}.json"
            report = root / "materialization" / f"{day}-extension12h.json"
            while not source.is_file() or not (archive / ".ml_archive_root.json").is_file():
                publish(state="waiting_for_source_or_mount", date=day, child_pid=None)
                time.sleep(30)
            if shutil.disk_usage(".").free < 20 * 1024**3:
                raise RuntimeError("internal disk headroom below 20 GiB; archive before continuing")
            if report.is_file():
                result = json.loads(report.read_text())
                if (result.get("version") != "historical-rl-materialization-v2-verified-coverage"
                    or not plan.is_file()
                    or result["candidate_manifest_sha256"] != hashlib.sha256(plan.read_bytes()).hexdigest()):
                    raise RuntimeError(f"existing extension report provenance mismatch: {day}")
                status["completed"].append(day)
                continue
            if not plan.is_file():
                run(day, "planning", ["-m", "rl_trader.historical_plan",
                    "--candidate-manifest", "data/rl_coin_agent_v2/historical/repair_round1_plan.json",
                    "--materialization-report", str(source), "--retry-status", "needs_extension",
                    "--retry-status", "missing_market_coverage", "--horizon-seconds", "43200",
                    "--precontext-seconds", "300", "--coverage-policy", "causal_enrichment_v4_information",
                    "--coverage-policy", "rl_campaign_repair_round1_v1", "--fetch-uncovered-intervals",
                    "--policy-version", policy, "--output", str(plan), "--write-plan"])
            # Reconstruct all known-owner paths, not only visually selected winners.
            run(day, "bundle", ["ml_pipeline/backfill_bundle_state.py", "--db", "data/ml_universe/universe.sqlite",
                "--candidate-manifest", str(plan), "--start-date", day, "--days", "1",
                "--horizon-seconds", "43200", "--workers", str(args.workers), "--execute"])
            manifest = archive / "raw_day_shards" / policy / day / "archive.manifest.json"
            if not manifest.is_file():
                run(day, "fetching", ["ml_pipeline/spool_enrichment_sharded.py", "--ml-db", "data/ml_universe/universe.sqlite",
                    "--spool-dir", scratch, "--policy-version", policy, "--start-date", day,
                    "--days", "1", "--workers", str(args.workers), "--compression-workers", "4",
                    "--queue-pages", "64", "--compact-decoder-fields", "--execute"])
                run(day, "archiving", ["ml_pipeline/archive_day_shard.py", "--ml-db", "data/ml_universe/universe.sqlite",
                    "--scratch-dir", scratch, "--archive-root", str(archive), "--policy-version", policy,
                    "--date", day, "--payload-projection", "swap-decoder-input-v1", "--delete-source"])
            run(day, "materializing", ["-m", "rl_trader.historical_materialize",
                "--candidate-manifest", str(plan), "--archive-root", str(archive),
                "--archive-policy", "causal_enrichment_v4_information",
                "--archive-policy", "rl_campaign_repair_round1_v1", "--archive-policy", policy,
                "--policy-archive-root", "rl_campaign_repair_round1_v1=data/rl_coin_agent_v2/historical/archive",
                "--date", day, "--horizon-seconds", "43200", "--output", str(report),
                "--trajectory-store", "data/rl_coin_agent_v3/market"])
            status["completed"].append(day)
        publish(state="complete", child_pid=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
