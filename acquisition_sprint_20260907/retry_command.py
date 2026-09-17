#!/usr/bin/env python3
"""Run one acquisition stage resumably, retrying transient failures."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import time


EXHAUSTED_MARKERS = (
    "insufficient credits", "credit balance exhausted", "credits exhausted",
    "quota exhausted", "monthly credits exceeded", "payment required",
)


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def publish(path: Path, **fields) -> None:
    current = json.loads(path.read_text()) if path.exists() else {}
    current.update(fields)
    current["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
    atomic_json(path, current)


def actual_exhaustion(log: Path) -> bool:
    if not log.exists():
        return False
    with log.open("rb") as handle:
        handle.seek(max(0, log.stat().st_size - 131_072))
        tail = handle.read().decode(errors="replace").lower()
    return any(marker in tail for marker in EXHAUSTED_MARKERS)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--mount-marker", type=Path, required=True)
    parser.add_argument("--minimum-free-gib", type=int, default=30)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        raise SystemExit("missing command")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    attempt = 0
    delay = 15
    while True:
        if not args.mount_marker.is_file():
            publish(args.status, state="waiting_for_mount", stage=args.stage,
                    child_pid=None, attempt=attempt)
            time.sleep(30)
            continue
        if shutil.disk_usage(".").free < args.minimum_free_gib * 1024**3:
            publish(args.status, state="waiting_for_disk_space", stage=args.stage,
                    child_pid=None, attempt=attempt)
            time.sleep(30)
            continue
        attempt += 1
        with args.log.open("a") as output:
            output.write(f"\nSTART {datetime.now(timezone.utc).isoformat()} attempt={attempt}\n")
            output.flush()
            child = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                     start_new_session=True)
            publish(args.status, state="running", stage=args.stage, pid=os.getpid(),
                    child_pid=child.pid, attempt=attempt, log=str(args.log))
            result = child.wait()
        if result == 0:
            publish(args.status, state="complete", stage=args.stage, child_pid=None,
                    attempt=attempt, exit_code=0)
            return 0
        if actual_exhaustion(args.log):
            publish(args.status, state="credit_exhausted", stage=args.stage, child_pid=None,
                    attempt=attempt, exit_code=result)
            return 75
        publish(args.status, state="transient_backoff", stage=args.stage, child_pid=None,
                attempt=attempt, exit_code=result, retry_in_seconds=delay)
        time.sleep(delay)
        delay = min(delay * 2, 120)


if __name__ == "__main__":
    raise SystemExit(main())
