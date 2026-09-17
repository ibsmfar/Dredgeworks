#!/usr/bin/env python3
"""Conservative scratch and memory admission check for one more queue part."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


ROOT = Path(__file__).resolve().parent / "continuous_first12h"
GIB = 1024**3


def pid_is_live(path: Path) -> bool:
    try:
        pid = int(path.read_text().strip())
        os.kill(pid, 0)
        return True
    except (FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
        return False


def pid_is_runnable(path: Path) -> bool:
    """Return false for dead, zombie, or explicitly stopped claim owners."""
    if not pid_is_live(path):
        return False
    pid = int(path.read_text().strip())
    try:
        result = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        # If process state cannot be inspected, retain the conservative claim.
        return True
    state = result.stdout.strip()
    return bool(state) and "T" not in state and not state.startswith("Z")


def memory_free_percent() -> int | None:
    try:
        result = subprocess.run(
            ["memory_pressure", "-Q"], capture_output=True, text=True, timeout=10
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"System-wide memory free percentage:\s*(\d+)%", result.stdout)
    return int(match.group(1)) if match else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-policy", required=True)
    parser.add_argument("--reserve-gib", type=int, default=30)
    parser.add_argument("--ratio-safety", type=float, default=1.25)
    parser.add_argument("--memory-min-free-percent", type=int, default=15)
    args = parser.parse_args()

    progress = json.loads((ROOT / "progress.json").read_text())
    parts = {row["policy_version"]: row for row in progress["parts"]}
    if args.candidate_policy not in parts:
        raise SystemExit(f"candidate is outside frozen parts: {args.candidate_policy}")

    ratios = [
        int(row["bytes"]) / int(row["estimated_transactions"])
        for row in progress["parts"]
        if row["state"] == "complete"
        and int(row.get("bytes") or 0) > 0
        and int(row.get("estimated_transactions") or 0) > 0
    ]
    if not ratios:
        raise SystemExit("no completed parts available to calibrate scratch admission")
    bytes_per_estimated_transaction = max(ratios) * args.ratio_safety

    active: set[str] = {args.candidate_policy}
    for policy in parts:
        if pid_is_live(ROOT / "jobs" / policy / ".running" / "owner.pid"):
            active.add(policy)
        # A stopped supervisor cannot make progress. Its singleton lease fences
        # it from launching later if a replacement reclaims this reservation.
        if pid_is_runnable(ROOT / "claims" / policy / "owner.pid"):
            active.add(policy)

    estimates = []
    remaining_bytes = 0
    for policy in sorted(active):
        row = parts[policy]
        day = row["cohort_local_date"]
        shard = ROOT / "staging" / "raw_day_shards" / policy / f"{day}.hsp3"
        current = shard.stat().st_size if shard.exists() else 0
        projected = max(
            current,
            int(int(row["estimated_transactions"]) * bytes_per_estimated_transaction),
        )
        remaining = projected - current
        remaining_bytes += remaining
        estimates.append(
            {
                "policy_version": policy,
                "current_bytes": current,
                "projected_bytes": projected,
                "remaining_bytes": remaining,
            }
        )

    free_bytes = shutil.disk_usage(ROOT / "staging").free
    reserve_bytes = args.reserve_gib * GIB
    projected_free_bytes = free_bytes - remaining_bytes
    free_memory_percent = memory_free_percent()
    disk_safe = projected_free_bytes >= reserve_bytes
    memory_safe = (
        free_memory_percent is None
        or free_memory_percent >= args.memory_min_free_percent
    )
    result = {
        "admit": disk_safe and memory_safe,
        "candidate_policy": args.candidate_policy,
        "active_with_candidate": estimates,
        "calibration": {
            "completed_parts": len(ratios),
            "max_bytes_per_estimated_transaction": max(ratios),
            "ratio_safety": args.ratio_safety,
            "admission_bytes_per_estimated_transaction": bytes_per_estimated_transaction,
        },
        "scratch": {
            "free_bytes": free_bytes,
            "unfinished_growth_bytes": remaining_bytes,
            "projected_free_bytes": projected_free_bytes,
            "reserve_bytes": reserve_bytes,
            "safe": disk_safe,
        },
        "memory": {
            "free_percent": free_memory_percent,
            "minimum_free_percent": args.memory_min_free_percent,
            "safe": memory_safe,
        },
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["admit"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
