#!/usr/bin/env python3
"""Archive one verified legacy-refetch cache, then optionally remove its local copy.

The external ``archive.manifest.json`` is the commit point. Local files are
deleted only after every external byte count and SHA-256 digest is rechecked.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

from archive_day_shard import ArchiveCopyLock, copy_verified, sha256_file
from legacy_completion_snapshot import load_snapshot
from spool_checkpoint_v2 import canonical_json, durable_atomic_write
from spool_enrichment_sharded import safe_policy


VERSION = "legacy-refetch-archive-v1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-manifest", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--delete-source", action="store_true")
    parser.add_argument("--verify-existing", action="store_true")
    return parser.parse_args()


def destination(args: argparse.Namespace) -> Path:
    return (
        args.archive_root
        / "legacy_refetch_cache"
        / safe_policy(args.policy_version)
        / args.date.isoformat()
    )


def _record(path: Path) -> dict[str, object]:
    return {"file": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)}


def _verify_record(directory: Path, record: dict, *, deep: bool = True) -> Path:
    path = directory / str(record["file"])
    if not path.is_file() or path.stat().st_size != int(record["bytes"]):
        raise RuntimeError(f"archive file missing or wrong size: {path}")
    if deep and sha256_file(path) != str(record["sha256"]):
        raise RuntimeError(f"archive checksum mismatch: {path}")
    return path


def validate_external(args: argparse.Namespace, *, deep: bool = True) -> dict:
    directory = destination(args)
    path = directory / "archive.manifest.json"
    if not path.is_file():
        raise FileNotFoundError(path)
    value = json.loads(path.read_text())
    if value.get("version") != VERSION or value.get("status") != "complete":
        raise RuntimeError("legacy-refetch archive is not committed")
    if value.get("date") != args.date.isoformat() or value.get("policy_version") != args.policy_version:
        raise RuntimeError("legacy-refetch archive identity mismatch")
    for field in ("shard", "checkpoint", "cache_manifest", "snapshot"):
        _verify_record(directory, value[field], deep=deep)
    cache_path = directory / str(value["cache_manifest"]["file"])
    cache = json.loads(cache_path.read_text())
    if cache.get("status") != "complete":
        raise RuntimeError("archived cache manifest is incomplete")
    if cache.get("source_snapshot_sha256") != str(value["snapshot"]["sha256"]):
        raise RuntimeError("archived cache/snapshot mismatch")
    return value


def validate_source(args: argparse.Namespace) -> tuple[dict, Path, Path]:
    cache = json.loads(args.cache_manifest.read_text())
    if cache.get("version") != "legacy-ingestion-cache-v1" or cache.get("status") != "complete":
        raise RuntimeError("source cache manifest is not complete")
    load_snapshot(args.snapshot, policy=args.policy_version, process_date=args.date)
    if cache.get("source_snapshot_sha256") != sha256_file(args.snapshot):
        raise RuntimeError("source cache names a different completion snapshot")
    shard = args.cache_manifest.parent / str(cache["shard"])
    checkpoint = args.cache_manifest.parent / str(cache["checkpoint"])
    if not shard.is_file() or shard.stat().st_size != int(cache["shard_bytes"]):
        raise RuntimeError("source cache shard missing or wrong size")
    if sha256_file(shard) != str(cache["shard_sha256"]):
        raise RuntimeError("source cache shard checksum mismatch")
    if not checkpoint.is_file() or sha256_file(checkpoint) != str(cache["checkpoint_sha256"]):
        raise RuntimeError("source cache checkpoint mismatch")
    return cache, shard, checkpoint


def remove_source(args: argparse.Namespace, external: dict) -> None:
    directory = args.cache_manifest.parent
    candidates = {
        "shard": directory / str(external["shard"]["file"]),
        "checkpoint": directory / str(external["checkpoint"]["file"]),
        "cache_manifest": args.cache_manifest,
    }
    for field, path in candidates.items():
        if path.exists():
            record = external[field]
            if path.stat().st_size != int(record["bytes"]) or sha256_file(path) != str(record["sha256"]):
                raise RuntimeError(f"local {field} conflicts with committed external copy")
    stem = args.date.isoformat()
    for path in (
        candidates["shard"], candidates["checkpoint"], candidates["cache_manifest"],
        directory / f"{stem}.resume-index.json.zst",
        directory / f"{stem}.clean-resume.json",
        directory / f"{stem}.writer.lock",
    ):
        path.unlink(missing_ok=True)


def main() -> int:
    args = parse_args()
    marker = args.archive_root / ".ml_archive_root.json"
    if not marker.is_file():
        raise SystemExit(f"external archive marker missing: {marker}")
    if args.verify_existing:
        external = validate_external(args, deep=True)
        if args.delete_source:
            remove_source(args, external)
        print(json.dumps({"status": "already_archived", **external}, sort_keys=True))
        return 0
    cache, shard, checkpoint = validate_source(args)
    directory = destination(args)
    directory.mkdir(parents=True, exist_ok=True)
    with ArchiveCopyLock(args.cache_manifest.parent):
        records = {
            "shard": _record(shard),
            "checkpoint": _record(checkpoint),
            "cache_manifest": _record(args.cache_manifest),
            "snapshot": _record(args.snapshot),
        }
        targets = {
            "shard": directory / shard.name,
            "checkpoint": directory / checkpoint.name,
            "cache_manifest": directory / "cache.manifest.json",
            "snapshot": directory / "legacy-completion.json",
        }
        for field, source in (
            ("shard", shard), ("checkpoint", checkpoint),
            ("cache_manifest", args.cache_manifest), ("snapshot", args.snapshot),
        ):
            records[field]["file"] = targets[field].name
            copy_verified(source, targets[field], str(records[field]["sha256"]))
        manifest = {
            "version": VERSION,
            "status": "complete",
            "date": args.date.isoformat(),
            "policy_version": args.policy_version,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "windows": int(cache["windows"]),
            "pages": int(cache["pages"]),
            "transactions": int(cache["transactions"]),
            **records,
        }
        durable_atomic_write(directory / "archive.manifest.json", canonical_json(manifest))
        external = validate_external(args, deep=True)
    if args.delete_source:
        remove_source(args, external)
    print(json.dumps({"status": "archived", **external}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
