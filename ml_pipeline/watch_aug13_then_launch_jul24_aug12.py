#!/usr/bin/env python3
"""One-use handoff from the Aug 13-22 job to the prior 20-day job."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parent.parent
JOBS_DIR = PROJECT_DIR / "data/ml_universe/jobs"
SOURCE_JOB = "aug13_through_aug22"
TARGET_JOB = "jul24_through_aug12"
SOURCE_MANIFEST = JOBS_DIR / f"{SOURCE_JOB}.json"
TARGET_MANIFEST = JOBS_DIR / f"{TARGET_JOB}.json"
HANDOFF_RECORD = JOBS_DIR / f"{SOURCE_JOB}_to_{TARGET_JOB}_handoff.json"
WATCH_LOG = JOBS_DIR / f"{SOURCE_JOB}_to_{TARGET_JOB}_watch.log"
LOCK_PATH = JOBS_DIR / f".{SOURCE_JOB}_to_{TARGET_JOB}.lock"
POLL_SECONDS = 60
ABSENT_PROCESS_LIMIT = 2


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def append_log(message: str) -> None:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    with WATCH_LOG.open("a") as handle:
        handle.write(f"[{utc_now()}] {message}\n")


def atomic_write(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def read_manifest(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def matching_process(job_name: str) -> bool:
    result = subprocess.run(
        ["ps", "-axo", "command="], capture_output=True, text=True, check=True
    )
    needle = f"run_historical_batch.py --job-name {job_name}"
    return any(needle in line for line in result.stdout.splitlines())


def validate_complete(source: dict[str, Any], saw_running: bool) -> list[str]:
    problems: list[str] = []
    if source.get("status") != "complete":
        problems.append(f"status={source.get('status')!r}")
    if source.get("issues"):
        problems.append(f"issues={source['issues']!r}")
    remaining = source.get("activity_remaining") or {}
    if int(remaining.get("pools", -1)) != 0:
        problems.append(f"activity_remaining={remaining!r}")
    bad_days = [
        row.get("local_date")
        for row in source.get("daily", [])
        if row.get("migration_status") != "complete"
        or row.get("activity_status") != "complete"
    ]
    if bad_days:
        problems.append(f"incomplete_days={bad_days!r}")
    # If the watcher did not observe this run, reject an old terminal manifest.
    if not saw_running and time.time() - SOURCE_MANIFEST.stat().st_mtime > 3600:
        problems.append("terminal source manifest is older than one hour")
    return problems


def target_already_started() -> bool:
    if TARGET_MANIFEST.exists():
        return True
    return matching_process(TARGET_JOB)


def launch_target() -> int:
    command = [
        sys.executable,
        str(PROJECT_DIR / "ml_pipeline/run_historical_batch.py"),
        "--job-name",
        TARGET_JOB,
        "--start-date",
        "2026-08-12",
        "--days",
        "20",
        "--deferred-workers",
        "8",
        "--execute",
    ]
    launcher_log = JOBS_DIR / f"{TARGET_JOB}_launcher.log"
    with launcher_log.open("a") as output:
        process = subprocess.Popen(
            command,
            cwd=PROJECT_DIR,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    atomic_write(
        HANDOFF_RECORD,
        {
            "status": "launched",
            "launched_at_utc": utc_now(),
            "source_job": SOURCE_JOB,
            "target_job": TARGET_JOB,
            "target_dates": ["2026-07-24", "2026-08-12"],
            "target_pid": process.pid,
            "command": command,
        },
    )
    append_log(f"launched {TARGET_JOB} as PID {process.pid}")
    return process.pid


def main() -> int:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        lock_fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        append_log("refused duplicate watcher: lock already exists")
        return 2
    with os.fdopen(lock_fd, "w") as handle:
        handle.write(f"{os.getpid()}\n")

    saw_running = False
    absent_process_polls = 0
    try:
        append_log(f"watching {SOURCE_JOB}")
        while True:
            if not SOURCE_MANIFEST.exists():
                append_log("refused handoff: source manifest is missing")
                return 3
            try:
                source = read_manifest(SOURCE_MANIFEST)
            except (OSError, json.JSONDecodeError) as exc:
                append_log(f"transient manifest read failure: {exc}")
                time.sleep(POLL_SECONDS)
                continue

            status = source.get("status")
            source_running = matching_process(SOURCE_JOB)
            # A restarted orchestrator may exist briefly before it replaces a
            # stale terminal manifest. Follow the live process rather than
            # rejecting that harmless startup race.
            if status != "complete" and source_running:
                saw_running = True
                absent_process_polls = 0
                time.sleep(POLL_SECONDS)
                continue
            if status == "running":
                saw_running = True
                if source_running:
                    absent_process_polls = 0
                else:
                    absent_process_polls += 1
                    if absent_process_polls >= ABSENT_PROCESS_LIMIT:
                        append_log("refused handoff: running manifest is stale; source process absent")
                        return 4
                time.sleep(POLL_SECONDS)
                continue

            if status != "complete":
                append_log(f"refused handoff: source ended with status {status!r}")
                return 5

            problems = validate_complete(source, saw_running)
            if problems:
                append_log("refused handoff: " + "; ".join(problems))
                return 6
            if target_already_started():
                append_log("refused duplicate launch: target manifest or process already exists")
                return 7
            launch_target()
            return 0
    finally:
        try:
            LOCK_PATH.unlink()
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
