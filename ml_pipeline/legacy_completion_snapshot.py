#!/usr/bin/env python3
"""Commit legacy page-spool completion logs for a staged-fetch handoff.

The legacy fetcher emits a ``status=spooled`` JSONL record only after a whole
window has reached its final pagination token.  After the legacy workers stop,
this tool fsyncs those logs, validates every completed window against SQLite,
and writes one atomic completion snapshot per day.  It deliberately does not
walk or re-read the NTFS page files.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from backfill_daily import day_window, descending_dates
from spool_enrichment_pages import DEFAULT_DB, load_windows


SNAPSHOT_VERSION = "legacy-page-spool-completion-v1"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def require_workers_stopped(job_dir: Path) -> None:
    path = job_dir / "processes.csv"
    if not path.is_file():
        raise RuntimeError(f"missing process registry: {path}")
    live: list[int] = []
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                pid = int(row["pid"])
            except (KeyError, TypeError, ValueError):
                continue
            if process_alive(pid):
                live.append(pid)
    if live:
        raise RuntimeError(f"legacy day workers are still running: {live}")


def fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def read_completed(log_path: Path, expected_ids: set[int]) -> list[dict[str, int]]:
    completed: dict[int, dict[str, int]] = {}
    with log_path.open(errors="strict") as handle:
        for line_number, line in enumerate(handle, 1):
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"invalid JSON at {log_path}:{line_number}: {exc}"
                ) from exc
            if row.get("status") != "spooled":
                continue
            window_id = int(row["window_id"])
            if window_id not in expected_ids:
                raise RuntimeError(
                    f"log names window {window_id} outside its calendar day"
                )
            record = {
                "window_id": window_id,
                "pages": int(row.get("pages") or 0),
                "transactions": int(row.get("transactions") or 0),
            }
            previous = completed.get(window_id)
            if previous is not None and previous != record:
                raise RuntimeError(
                    f"conflicting completion records for window {window_id}"
                )
            completed[window_id] = record
    return [completed[key] for key in sorted(completed)]


def load_snapshot(
    path: Path, *, policy: str | None = None, process_date: date | None = None
) -> dict[str, Any]:
    value = json.loads(path.read_text())
    if value.get("version") != SNAPSHOT_VERSION:
        raise RuntimeError(f"unsupported legacy completion snapshot: {path}")
    if value.get("status") != "complete":
        raise RuntimeError(f"legacy completion snapshot is not committed: {path}")
    if policy is not None and value.get("policy_version") != policy:
        raise RuntimeError(f"legacy completion policy mismatch: {path}")
    if process_date is not None and value.get("date") != process_date.isoformat():
        raise RuntimeError(f"legacy completion date mismatch: {path}")
    records = value.get("window_records")
    if not isinstance(records, list):
        raise RuntimeError(f"legacy completion records are invalid: {path}")
    ids = [int(row["window_id"]) for row in records]
    if ids != sorted(set(ids)):
        raise RuntimeError(f"legacy completion IDs are duplicated/unsorted: {path}")
    if len(ids) != int(value.get("completed_windows", -1)):
        raise RuntimeError(f"legacy completion count mismatch: {path}")
    return value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--newest-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--legacy-spool-root", type=Path, required=True)
    parser.add_argument("--require-workers-stopped", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.require_workers_stopped:
        require_workers_stopped(args.job_dir)
    summaries = []
    for process_date in descending_dates(args.newest_date, args.days):
        log_path = args.job_dir / f"fetch_{process_date.isoformat()}.jsonl"
        if not log_path.is_file():
            raise RuntimeError(f"missing legacy completion log: {log_path}")
        bounds = day_window(process_date, args.timezone)
        expected = load_windows(
            args.ml_db,
            args.policy_version,
            bounds.start_epoch,
            bounds.end_epoch_exclusive,
        )
        expected_ids = {window.id for window in expected}
        fsync_file(log_path)
        records = read_completed(log_path, expected_ids)
        output = args.output_dir / f"legacy_completed_{process_date.isoformat()}.json"
        value = {
            "version": SNAPSHOT_VERSION,
            "status": "complete",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "date": process_date.isoformat(),
            "policy_version": args.policy_version,
            "source_job": str(args.job_dir.resolve()),
            "source_log": {
                "file": str(log_path.resolve()),
                "bytes": log_path.stat().st_size,
                "sha256": sha256_file(log_path),
            },
            "legacy_spool_root": str(args.legacy_spool_root.resolve()),
            "expected_windows": len(expected_ids),
            "completed_windows": len(records),
            "window_records": records,
        }
        atomic_json(output, value)
        load_snapshot(output, policy=args.policy_version, process_date=process_date)
        summaries.append(
            {
                "date": process_date.isoformat(),
                "expected_windows": len(expected_ids),
                "completed_windows": len(records),
                "snapshot": str(output),
            }
        )
    print(json.dumps({"status": "complete", "days": summaries}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
