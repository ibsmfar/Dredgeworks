"""Read-only archive manifest and legacy completion verification."""

from __future__ import annotations
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any
from .spool_pages import safe_policy

ARCHIVE_MANIFEST_VERSION = "helius-day-archive-v1"
COPY_CHUNK_BYTES = 8 * 1024 * 1024
SNAPSHOT_VERSION = "legacy-page-spool-completion-v1"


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
