"""Bounded full-source repairs for every incomplete observed-price campaign."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

from .corpus_queue import atomic_json
from .historical_plan import load_candidate_manifest, plan_candidate, store_plan

POLICY = "rl_observed_extension6h_v1"
HORIZON = 21600


def repair_profile(hours, representation="observed", policy_version=None, trajectory_store=None):
    if hours not in (6, 12, 24):
        raise ValueError("supported repair horizons are 6, 12 or 24 hours")
    if representation not in {"observed", "observed-clean"}:
        raise ValueError("repair representation must use observed prices")
    # Longer repairs always use a separate source policy and immutable store.
    suffix = "" if hours == 6 else str(hours) + "h"
    version = "v6" if representation == "observed-clean" else "v5"
    policy = policy_version or f"rl_observed_extension{hours}h_v1"
    if not re.fullmatch(r"rl_observed_[a-z0-9_]+", policy):
        raise ValueError("repair policy must be a safe rl_observed_ namespace")
    return (policy, hours * 3600,
            str(trajectory_store) if trajectory_store is not None else
            f"data/rl_coin_agent_{version}/observed_market_repaired{suffix}")


def selected_candidates(source, report_paths):
    seeds = {c.mint: c for c in load_candidate_manifest(source, maximum_market_cap_usd=7_000_000)}
    selected = {}
    for path in report_paths:
        report = json.loads(path.read_text())
        if report.get("contract") not in {"observed-swap-price-flow-v1", "observed-swap-price-flow-v2"}:
            raise ValueError("repair requires an observed-price source report")
        for row in report["results"]:
            if row["status"] not in {"missing_market_coverage", "needs_extension"}:
                continue
            # Recover an earlier verified activation instead of starting at an
            # old late probe. Conversely, incomplete source coverage must not
            # make a later resurfacing erase an earlier recorded candidate.
            # This is a FETCH anchor; construction still recomputes the gate.
            seed = seeds[row["mint"]]
            anchor = min(seed.trigger_epoch, int(row["activation_epoch"]))
            c = replace(seed, trigger_epoch=anchor)
            if c.mint in selected and selected[c.mint] != c:
                raise ValueError("conflicting repair activation")
            selected[c.mint] = c
    return sorted(selected.values(), key=lambda c: (c.migrated_epoch, c.mint))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-manifest", type=Path, required=True)
    parser.add_argument("--report", type=Path, action="append", required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--horizon-hours", type=int, choices=(6, 12, 24), default=6)
    parser.add_argument("--representation", choices=("observed", "observed-clean"), default="observed")
    parser.add_argument("--policy-version", help="New raw archive namespace for a distinct repair cohort")
    parser.add_argument("--trajectory-store", type=Path, help="Separate output for another cohort at the same horizon")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    policy, horizon, trajectory_store = repair_profile(args.horizon_hours, args.representation, args.policy_version, args.trajectory_store)
    if not 1 <= args.workers <= 8:
        raise ValueError("reserve bandwidth for existing live capture and download jobs")
    candidates = selected_candidates(args.candidate_manifest, args.report)
    args.state_dir.mkdir(parents=True, exist_ok=True)
    with (args.state_dir / "owner.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = Path("data/ml_universe/universe.sqlite")
        connection = sqlite3.connect(db if args.execute else f"file:{db}?mode=ro", uri=not args.execute)
        connection.execute("PRAGMA busy_timeout=60000")
        # Refetch one continuous interval per unresolved coin. Existing plans
        # alone are not verified coverage; simplicity avoids skipping gaps.
        windows = [w for c in candidates for w in plan_candidate(connection, c,
            horizon_seconds=horizon, precontext_seconds=300,
            coverage_policies=(), fetch_uncovered_intervals=True)]
        plan = {"version": "observed-price-full-source-repair-v1", "policy_version": policy,
            "horizon_seconds": horizon, "candidates": len(candidates),
            "candidates_detail": [asdict(c) for c in candidates],
            "windows_detail": [asdict(w) for w in windows],
            "source_report_sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in args.report},
            "selection": "all missing coverage and needs-extension cases, irrespective of returns",
            "note": ("A six-hour fetch boundary is not an episode retirement. Legacy trigger mcap/share are provenance only; gate is recomputed."
                     if args.horizon_hours == 6 else
                     f"A {args.horizon_hours}-hour fetch boundary is not an episode retirement. Legacy trigger mcap/share are provenance only; gate is recomputed.")}
        if args.representation == "observed-clean":
            plan["representation"] = args.representation
        if args.trajectory_store is not None:
            plan["trajectory_store"] = trajectory_store
        plan_path = args.state_dir / "plan.json"
        if plan_path.exists() and json.loads(plan_path.read_text()) != plan:
            raise ValueError("repair plan changed; use a new immutable state directory")
        atomic_json(plan_path, plan)
        if not args.execute:
            print(json.dumps({"candidates": len(candidates), "windows": len(windows), "plan": str(plan_path)}))
            return
        store_plan(connection, policy, windows, replace=False)
        connection.close()
        state = {"pid": os.getpid(), "policy": policy, "plan": str(plan_path), "completed": []}
        def publish(**fields):
            state.update(fields, updated_at_utc=datetime.now(timezone.utc).isoformat())
            atomic_json(args.state_dir / "status.json", state)
        def run(day, stage, command):
            log = args.state_dir / f"{day}-{stage}.log"
            with log.open("a") as out:
                child = subprocess.Popen([sys.executable, "-u", *command], stdout=out, stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        publish(state=stage, date=day, child_pid=child.pid, log=str(log))
                        time.sleep(10)
                except BaseException:
                    child.terminate()
                    child.wait(timeout=15)
                    raise
            if child.returncode:
                publish(state="needs_triage", child_pid=None, exit_code=child.returncode)
                raise RuntimeError(f"{day} {stage} failed; inspect {log}")
        from zoneinfo import ZoneInfo
        days = sorted({datetime.fromtimestamp(c.migrated_epoch, ZoneInfo("America/Toronto")).date().isoformat() for c in candidates})
        scratch = "data/rl_coin_agent_v5/staging/raw_day_shards"
        for day in days:
            while not (args.archive_root / ".ml_archive_root.json").is_file() or shutil.disk_usage(".").free < 25 * 1024**3:
                publish(state="waiting_for_mount_or_disk", date=day, child_pid=None)
                time.sleep(30)
            manifest = args.archive_root / "raw_day_shards" / policy / day / "archive.manifest.json"
            if not manifest.exists():
                run(day, "fetching", ["ml_pipeline/spool_enrichment_sharded.py", "--ml-db", str(db),
                    "--spool-dir", scratch, "--policy-version", policy, "--start-date", day, "--days", "1",
                    "--workers", str(args.workers), "--compression-workers", "4", "--queue-pages", "64",
                    "--timeout", "30", "--retries", "5", "--execute"])
                run(day, "archiving", ["ml_pipeline/archive_day_shard.py", "--ml-db", str(db),
                    "--scratch-dir", scratch, "--archive-root", str(args.archive_root), "--policy-version", policy,
                    "--date", day, "--payload-projection", "helius-full-transaction-v1", "--delete-source"])
            else:
                from archive_day_shard import validate_existing
                from datetime import date
                validate_existing(args.archive_root, policy, date.fromisoformat(day), deep=False)
            run(day, "bundle", ["ml_pipeline/backfill_bundle_state.py", "--db", str(db),
                "--candidate-manifest", str(plan_path), "--start-date", day, "--days", "1",
                "--horizon-seconds", str(horizon), "--workers", str(args.workers), "--execute"])
            # New output only; leave the frozen pilot and original expanded
            # reports intact. Audit these repairs before any combined admission.
            report = args.state_dir / "materialization" / f"{day}.json"
            if not report.exists():
                run(day, "materializing", ["-m", "rl_trader.curve_corpus", "--representation", args.representation,
                    "--candidate-manifest", str(plan_path), "--date", day, "--horizon-seconds", str(horizon),
                    "--archive-root", str(args.archive_root), "--archive-policy", "causal_enrichment_v4_information",
                    "--archive-policy", "rl_campaign_repair_round1_v1", "--archive-policy", policy,
                    "--policy-archive-root", "rl_campaign_repair_round1_v1=data/rl_coin_agent_v2/historical/archive",
                    "--output", str(report), "--trajectory-store", trajectory_store])
            state["completed"].append(day)
        publish(state="complete", child_pid=None)


if __name__ == "__main__":
    main()
