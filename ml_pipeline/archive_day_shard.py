#!/usr/bin/env python3
"""Verify one local HSP3 day shard and atomically archive it externally.

The external completion manifest is the commit point. A partial shard copy is
never accepted as complete. Local source files are removed only after the
external shard and checkpoint match their source SHA-256 digests.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

from backfill_daily import day_window
from sharded_spool_v3 import FORMAT_VERSION, ShardWriter
from spool_checkpoint_v2 import canonical_json, durable_atomic_write
from spool_enrichment_pages import DEFAULT_DB, load_windows
from spool_enrichment_sharded import existing_shard_prefix, safe_policy
from legacy_completion_snapshot import load_snapshot

ARCHIVE_MANIFEST_VERSION = "helius-day-archive-v1"
COPY_CHUNK_BYTES = 8 * 1024 * 1024


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--scratch-dir", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--delete-source", action="store_true")
    parser.add_argument("--verify-existing", action="store_true")
    parser.add_argument(
        "--payload-projection",
        choices=("helius-full-transaction-v1", "swap-decoder-input-v1"),
        default="helius-full-transaction-v1",
        help="Semantic payload stored inside each HSP3 page.",
    )
    parser.add_argument(
        "--legacy-completion",
        type=Path,
        help="Committed legacy completion snapshot whose windows remain in raw_spool.",
    )
    return parser.parse_args()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(COPY_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def archive_directory(root: Path, policy: str, value: date) -> Path:
    return root / "raw_day_shards" / safe_policy(policy) / value.isoformat()


def manifest_path(root: Path, policy: str, value: date) -> Path:
    return archive_directory(root, policy, value) / "archive.manifest.json"


def validate_existing(root: Path, policy: str, value: date, *, deep: bool) -> dict:
    path = manifest_path(root, policy, value)
    if not path.exists():
        raise FileNotFoundError(path)
    manifest = json.loads(path.read_text())
    if manifest.get("version") != ARCHIVE_MANIFEST_VERSION:
        raise RuntimeError("unsupported external archive manifest")
    if manifest.get("status") != "complete":
        raise RuntimeError("external archive manifest is not complete")
    if (
        manifest.get("policy_version") != policy
        or manifest.get("date") != value.isoformat()
    ):
        raise RuntimeError("external archive manifest identity mismatch")
    directory = path.parent
    fields = ["shard", "checkpoint"]
    if manifest.get("legacy_completion") is not None:
        fields.append("legacy_completion")
    for field in fields:
        record = manifest[field]
        target = directory / record["file"]
        if not target.is_file() or target.stat().st_size != int(record["bytes"]):
            raise RuntimeError(f"external {field} missing or wrong size")
        if deep and sha256_file(target) != record["sha256"]:
            raise RuntimeError(f"external {field} checksum mismatch")
    return manifest


def copy_verified(source: Path, destination: Path, expected_sha256: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.stat().st_size != source.stat().st_size:
            raise RuntimeError(f"conflicting external file size: {destination}")
        if sha256_file(destination) != expected_sha256:
            raise RuntimeError(f"conflicting external file checksum: {destination}")
        return
    partial = destination.with_name(f".{destination.name}.partial")
    if partial.exists():
        partial.unlink()
    with source.open("rb") as incoming, partial.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, length=COPY_CHUNK_BYTES)
        outgoing.flush()
        os.fsync(outgoing.fileno())
    if partial.stat().st_size != source.stat().st_size:
        raise RuntimeError(f"external copy size mismatch: {partial}")
    if sha256_file(partial) != expected_sha256:
        raise RuntimeError(f"external copy checksum mismatch: {partial}")
    os.replace(partial, destination)


class ArchiveCopyLock:
    """Serialize large external writes while local fetchers continue."""

    def __init__(self, scratch_root: Path) -> None:
        scratch_root.mkdir(parents=True, exist_ok=True)
        self.path = scratch_root / ".external-archive-copy.lock"
        self.handle = None

    def __enter__(self):
        self.handle = self.path.open("a+b")
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, _kind, _value, _traceback) -> None:
        assert self.handle is not None
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        self.handle.close()


def verify_local(args: argparse.Namespace) -> tuple[dict, Path, Path, dict | None]:
    directory = args.scratch_dir / safe_policy(args.policy_version)
    shard_name = args.date.isoformat()
    shard = directory / f"{shard_name}.hsp3"
    checkpoint = directory / f"{shard_name}.checkpoint.json"
    if not shard.is_file() or not checkpoint.is_file():
        raise RuntimeError("local day shard or checkpoint is missing")
    bounds = day_window(args.date, args.timezone)
    all_windows = load_windows(
        args.ml_db,
        args.policy_version,
        bounds.start_epoch,
        bounds.end_epoch_exclusive,
    )
    legacy = None
    legacy_ids: set[int] = set()
    legacy_completion = getattr(args, "legacy_completion", None)
    if legacy_completion is not None:
        legacy = load_snapshot(
            legacy_completion,
            policy=args.policy_version,
            process_date=args.date,
        )
        legacy_ids = {int(row["window_id"]) for row in legacy["window_records"]}
    all_ids = {window.id for window in all_windows}
    unknown = legacy_ids - all_ids
    if unknown:
        raise RuntimeError(
            f"legacy completion contains windows outside archive day: {sorted(unknown)[:10]}"
        )
    windows = [window for window in all_windows if window.id not in legacy_ids]
    pages = transactions = 0
    # Full verification deliberately ignores the clean-resume shortcut.
    with ShardWriter(directory, shard_name, full_verify=True) as writer:
        for window in windows:
            ordinal, count, _token, complete = existing_shard_prefix(writer, window)
            if not complete:
                raise RuntimeError(f"incomplete local enrichment window {window.id}")
            pages += ordinal - window.db_pages
            transactions += count
        records = len(writer.catalog)
    if records != pages:
        raise RuntimeError("day shard record count does not match verified pages")
    return (
        {
            "windows": len(all_windows),
            "sharded_windows": len(windows),
            "legacy_completed_windows": len(legacy_ids),
            "pages": pages,
            "transactions": transactions,
            "records": records,
        },
        shard,
        checkpoint,
        legacy,
    )


def remove_local_day(shard: Path, checkpoint: Path) -> None:
    stem = shard.with_suffix("")
    candidates = [
        shard,
        checkpoint,
        shard.with_name(f"{stem.name}.resume-index.json.zst"),
        shard.with_name(f"{stem.name}.clean-resume.json"),
        shard.with_name(f"{stem.name}.writer.lock"),
    ]
    for path in candidates:
        if path.exists():
            path.unlink()


def remove_matching_local_archive(args: argparse.Namespace, manifest: dict) -> None:
    directory = args.scratch_dir / safe_policy(args.policy_version)
    shard = directory / manifest["shard"]["file"]
    checkpoint = directory / manifest["checkpoint"]["file"]
    existing = [path for path in (shard, checkpoint) if path.exists()]
    if not existing:
        return
    if len(existing) != 2:
        raise RuntimeError("only part of the local archived day remains")
    if shard.stat().st_size != int(manifest["shard"]["bytes"]):
        raise RuntimeError("local shard conflicts with committed external archive")
    if checkpoint.stat().st_size != int(manifest["checkpoint"]["bytes"]):
        raise RuntimeError("local checkpoint conflicts with committed external archive")
    if sha256_file(shard) != manifest["shard"]["sha256"]:
        raise RuntimeError("local shard checksum conflicts with external archive")
    if sha256_file(checkpoint) != manifest["checkpoint"]["sha256"]:
        raise RuntimeError("local checkpoint checksum conflicts with external archive")
    remove_local_day(shard, checkpoint)


def main() -> int:
    args = parse_args()
    marker = args.archive_root / ".ml_archive_root.json"
    if not marker.is_file():
        raise SystemExit(f"external archive marker missing: {marker}")
    if args.verify_existing:
        manifest = validate_existing(
            args.archive_root, args.policy_version, args.date, deep=True
        )
        if args.delete_source:
            remove_matching_local_archive(args, manifest)
        print(json.dumps({"status": "already_archived", **manifest}, sort_keys=True))
        return 0

    verified = verify_local(args)
    if len(verified) == 3:  # Compatibility with isolated test/mocked verifiers.
        summary, shard, checkpoint = verified
        legacy = None
    else:
        summary, shard, checkpoint, legacy = verified
    shard_sha = sha256_file(shard)
    checkpoint_sha = sha256_file(checkpoint)
    with ArchiveCopyLock(args.scratch_dir):
        destination = archive_directory(
            args.archive_root, args.policy_version, args.date
        )
        destination.mkdir(parents=True, exist_ok=True)
        external_shard = destination / shard.name
        external_checkpoint = destination / checkpoint.name
        copy_verified(shard, external_shard, shard_sha)
        copy_verified(checkpoint, external_checkpoint, checkpoint_sha)
        external_legacy = None
        legacy_sha = None
        if legacy is not None:
            legacy_completion = getattr(args, "legacy_completion", None)
            assert legacy_completion is not None
            legacy_sha = sha256_file(legacy_completion)
            external_legacy = destination / "legacy-completion.json"
            copy_verified(legacy_completion, external_legacy, legacy_sha)
        # Re-read both external files before committing completion.
        if sha256_file(external_shard) != shard_sha:
            raise RuntimeError("post-copy external shard checksum mismatch")
        if sha256_file(external_checkpoint) != checkpoint_sha:
            raise RuntimeError("post-copy external checkpoint checksum mismatch")
        if external_legacy is not None and sha256_file(external_legacy) != legacy_sha:
            raise RuntimeError("post-copy legacy completion checksum mismatch")
        manifest = {
            "version": ARCHIVE_MANIFEST_VERSION,
            "archive_format": FORMAT_VERSION,
            "status": "complete",
            "policy_version": args.policy_version,
            "date": args.date.isoformat(),
            "payload_projection": getattr(
                args, "payload_projection", "helius-full-transaction-v1"
            ),
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            **summary,
            "shard": {
                "file": external_shard.name,
                "bytes": external_shard.stat().st_size,
                "sha256": shard_sha,
            },
            "checkpoint": {
                "file": external_checkpoint.name,
                "bytes": external_checkpoint.stat().st_size,
                "sha256": checkpoint_sha,
            },
        }
        if external_legacy is not None:
            manifest["legacy_completion"] = {
                "file": external_legacy.name,
                "bytes": external_legacy.stat().st_size,
                "sha256": legacy_sha,
                "legacy_spool_root": legacy["legacy_spool_root"],
            }
        durable_atomic_write(
            destination / "archive.manifest.json", canonical_json(manifest)
        )
        validate_existing(args.archive_root, args.policy_version, args.date, deep=True)
    if args.delete_source:
        remove_local_day(shard, checkpoint)
    print(json.dumps({"status": "archived", **manifest}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
