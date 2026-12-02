#!/usr/bin/env python3
"""Turn committed archive days into independent causal model-ready shards.

No Helius requests are made.  Days are processed independently and published
atomically, so a failure cannot contaminate completed days.  Large temporary
SQLite sources are removed only after the final NumPy artifact and manifest
have passed validation.
"""

from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "tools/acquisition"))

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from archive_day_shard import manifest_path
from backfill_daily import day_window


DEFAULT_POLICY = "causal_enrichment_v4_information"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--legacy-snapshot-dir", type=Path, required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--end-date", type=date.fromisoformat, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--scratch-root", type=Path, required=True)
    parser.add_argument("--policy-version", default=DEFAULT_POLICY)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--keep-intermediate", action="store_true")
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def dates_between(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError("--end-date must not precede --start-date")
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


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
    finally:
        Path(temporary).unlink(missing_ok=True)


def source_for_day(args: argparse.Namespace, value: date) -> tuple[str, Path | None]:
    if manifest_path(args.archive_root, args.policy_version, value).is_file():
        return "hsp3_or_hybrid", None
    snapshot = (
        args.legacy_snapshot_dir / f"legacy_completed_{value.isoformat()}.json"
    )
    if not snapshot.is_file():
        raise RuntimeError(f"no committed source found for {value}")
    return "legacy", snapshot


def run_logged(command: list[str], log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as log:
        log.write("$ " + " ".join(command) + "\n")
        log.flush()
        completed = subprocess.run(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        if completed.returncode:
            raise RuntimeError(
                f"command failed with exit {completed.returncode}; see {log_path}"
            )


def validate_artifact(npz_path: Path) -> dict[str, Any]:
    manifest_path_value = npz_path.with_suffix(".manifest.json")
    if not npz_path.is_file() or not manifest_path_value.is_file():
        raise RuntimeError(f"model artifact is incomplete: {npz_path}")
    manifest = json.loads(manifest_path_value.read_text())
    digest = sha256_file(npz_path)
    expected = manifest.get("artifact_sha256")
    if expected is not None and digest != expected:
        raise RuntimeError(f"model artifact checksum mismatch: {npz_path}")
    with np.load(npz_path) as values:
        required = {
            "features", "targets", "observation_epoch", "campaign_start_epoch",
            "campaign_ordinal", "mint_code",
        }
        if set(values.files) != required:
            raise RuntimeError(f"unexpected arrays in {npz_path}: {values.files}")
        rows = len(values["observation_epoch"])
        if rows <= 0 or any(len(values[name]) != rows for name in required):
            raise RuntimeError(f"row-count mismatch in {npz_path}")
        feature_shape = tuple(values["features"].shape)
        target_shape = tuple(values["targets"].shape)
    if feature_shape != (rows, int(manifest["feature_count"])):
        raise RuntimeError(f"feature contract mismatch in {npz_path}")
    if target_shape != (rows, int(manifest["target_count"])):
        raise RuntimeError(f"target contract mismatch in {npz_path}")
    return {
        "path": str(npz_path.resolve()),
        "manifest": str(manifest_path_value.resolve()),
        "sha256": digest,
        "rows": rows,
        "mints": int(len(manifest["mints"])),
        "feature_count": int(manifest["feature_count"]),
        "target_count": int(manifest["target_count"]),
        "contract_fingerprint": str(manifest["contract_fingerprint"]),
        "feature_names": manifest["feature_names"],
        "target_names": manifest["target_names"],
    }


def completed_day(npz_path: Path, expected_version: str) -> dict[str, Any] | None:
    try:
        result = validate_artifact(npz_path)
        manifest = json.loads(npz_path.with_suffix(".manifest.json").read_text())
        return result if manifest.get("dataset_version") == expected_version else None
    except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError):
        return None


def process_day(args: argparse.Namespace, value: date) -> dict[str, Any]:
    source_kind, snapshot = source_for_day(args, value)
    version = f"trajectory_5s_v3_usd_{value.isoformat()}"
    day_dir = args.output_root / value.isoformat()
    output = day_dir / "trajectory_v3_usd.npz"
    existing = completed_day(output, version)
    if existing is not None:
        return {"date": value.isoformat(), "status": "already_complete", **existing}
    day_dir.mkdir(parents=True, exist_ok=True)
    reference = args.output_root / "reference" / f"sol_usd_{value.isoformat()}.json"
    log = day_dir / "materialization.log"
    state_path = day_dir / "pipeline.manifest.json"
    state: dict[str, Any] = {
        "schema_version": "archived-model-day-pipeline-v1",
        "status": "running",
        "date": value.isoformat(),
        "source_kind": source_kind,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    atomic_json(state_path, state)
    try:
        if not reference.is_file():
            bounds = day_window(value, args.timezone)
            start = datetime.fromtimestamp(
                bounds.start_epoch - 7200, timezone.utc
            ).isoformat()
            end = datetime.fromtimestamp(
                bounds.end_epoch_exclusive + 7200, timezone.utc
            ).isoformat()
            run_logged([
                sys.executable,
                str(Path(__file__).resolve().parents[2] / "tools/acquisition/fetch_sol_usd_candles.py"),
                "--start", start,
                "--end", end,
                "--output", str(reference),
            ], log)
        command = [
            sys.executable,
            str(Path(__file__).with_name("materialize_archive_trajectory.py")),
            "--universe-db", str(args.universe_db),
            "--archive-root", str(args.archive_root),
            "--policy-version", args.policy_version,
            "--date", value.isoformat(),
            "--timezone", args.timezone,
            "--sol-usd", str(reference),
            "--output", str(output),
            "--dataset-version", version,
            "--workers", str(args.workers),
            "--replace",
        ]
        if snapshot is not None:
            command.extend(("--legacy-snapshot", str(snapshot)))
        run_logged(command, log)
        artifact = validate_artifact(output)
        state.update({
            "status": "complete",
            "finished_at_utc": datetime.now(timezone.utc).isoformat(),
            "artifact": artifact,
        })
        atomic_json(state_path, state)
        return {"date": value.isoformat(), "status": "complete", **artifact}
    except BaseException as exc:
        state.update({
            "status": "error",
            "failed_at_utc": datetime.now(timezone.utc).isoformat(),
            "error": str(exc),
        })
        atomic_json(state_path, state)
        raise


def write_index(output_root: Path, results: list[dict[str, Any]]) -> Path:
    complete = [row for row in results if row["status"] in {"complete", "already_complete"}]
    if not complete:
        raise RuntimeError("cannot write an empty model dataset index")
    contracts = {row["contract_fingerprint"] for row in complete}
    feature_contracts = {json.dumps(row["feature_names"]) for row in complete}
    target_contracts = {json.dumps(row["target_names"]) for row in complete}
    if len(contracts) != 1 or len(feature_contracts) != 1 or len(target_contracts) != 1:
        raise RuntimeError("daily model shard contracts differ")
    value = {
        "schema_version": "trajectory-daily-index-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "contract_fingerprint": next(iter(contracts)),
        "feature_names": complete[0]["feature_names"],
        "target_names": complete[0]["target_names"],
        "days": [
            {key: row[key] for key in ("date", "path", "manifest", "sha256", "rows", "mints")}
            for row in sorted(complete, key=lambda item: item["date"])
        ],
        "total_rows": sum(int(row["rows"]) for row in complete),
        "total_day_mints": sum(int(row["mints"]) for row in complete),
        "warning": "Indexing model-ready shards is not evidence of predictive edge.",
    }
    path = output_root / "trajectory_daily_index.json"
    atomic_json(path, value)
    return path


def main() -> int:
    args = parse_args()
    values = dates_between(args.start_date, args.end_date)
    sources = []
    for value in values:
        kind, snapshot = source_for_day(args, value)
        sources.append({
            "date": value.isoformat(),
            "kind": kind,
            "snapshot": str(snapshot) if snapshot else None,
        })
    if not args.execute:
        print(json.dumps({
            "status": "dry_run",
            "days": sources,
            "message": "add --execute to decode and materialize; no Helius calls are made",
        }, indent=2))
        return 0
    if not 1 <= args.workers <= 12:
        raise SystemExit("--workers must be between 1 and 12")
    args.output_root.mkdir(parents=True, exist_ok=True)
    args.scratch_root.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for value in values:
        result = process_day(args, value)
        results.append(result)
        print(json.dumps({
            "date": value.isoformat(),
            "status": result["status"],
            "rows": result["rows"],
            "mints": result["mints"],
        }), flush=True)
    index = write_index(args.output_root, results)
    print(json.dumps({
        "status": "complete",
        "days": len(results),
        "index": str(index),
        "rows": sum(int(row["rows"]) for row in results),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
