"""Validated, memory-conscious access to daily trajectory dataset shards."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class IndexedDay:
    date: str
    path: Path
    manifest: Path
    sha256: str
    rows: int
    mints: int


@dataclass(frozen=True)
class DatasetIndex:
    path: Path
    contract_fingerprint: str
    feature_names: tuple[str, ...]
    target_names: tuple[str, ...]
    days: tuple[IndexedDay, ...]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def load_index(path: Path, *, verify_hashes: bool = False) -> DatasetIndex:
    value = json.loads(path.read_text())
    if value.get("schema_version") != "trajectory-daily-index-v1":
        raise RuntimeError(f"unsupported trajectory index: {path}")
    days = tuple(
        IndexedDay(
            date=str(row["date"]),
            path=Path(str(row["path"])),
            manifest=Path(str(row["manifest"])),
            sha256=str(row["sha256"]),
            rows=int(row["rows"]),
            mints=int(row["mints"]),
        )
        for row in value["days"]
    )
    if [item.date for item in days] != sorted({item.date for item in days}):
        raise RuntimeError("trajectory index dates are duplicated or unsorted")
    for item in days:
        if not item.path.is_file() or not item.manifest.is_file():
            raise RuntimeError(f"trajectory shard is missing: {item.date}")
        manifest = json.loads(item.manifest.read_text())
        if manifest.get("contract_fingerprint") != value["contract_fingerprint"]:
            raise RuntimeError(f"trajectory contract drift on {item.date}")
        if manifest.get("feature_names") != value["feature_names"]:
            raise RuntimeError(f"trajectory feature drift on {item.date}")
        if manifest.get("target_names") != value["target_names"]:
            raise RuntimeError(f"trajectory target drift on {item.date}")
        if int(manifest.get("rows", -1)) != item.rows:
            raise RuntimeError(f"trajectory row-count drift on {item.date}")
        if verify_hashes and _sha256(item.path) != item.sha256:
            raise RuntimeError(f"trajectory checksum mismatch on {item.date}")
    return DatasetIndex(
        path=path,
        contract_fingerprint=str(value["contract_fingerprint"]),
        feature_names=tuple(str(name) for name in value["feature_names"]),
        target_names=tuple(str(name) for name in value["target_names"]),
        days=days,
    )


def iter_selected_arrays(
    index: DatasetIndex,
    *,
    dates: Sequence[str] | None = None,
    feature_names: Sequence[str] | None = None,
    target_names: Sequence[str] | None = None,
) -> Iterator[dict[str, np.ndarray | str | list[str]]]:
    """Load one day at a time and only copy requested matrix columns."""
    selected_dates = set(dates) if dates is not None else None
    selected_features = list(feature_names or index.feature_names)
    selected_targets = list(target_names or index.target_names)
    feature_indices = [index.feature_names.index(name) for name in selected_features]
    target_indices = [index.target_names.index(name) for name in selected_targets]
    global_mints: dict[str, int] = {}
    for day in index.days:
        if selected_dates is not None and day.date not in selected_dates:
            continue
        manifest = json.loads(day.manifest.read_text())
        local_mints = [str(value) for value in manifest["mints"]]
        with np.load(day.path) as values:
            local_codes = values["mint_code"].astype(np.int64, copy=False)
            global_codes = np.fromiter(
                (
                    global_mints.setdefault(local_mints[int(code)], len(global_mints))
                    for code in local_codes
                ),
                dtype=np.int64,
                count=len(local_codes),
            )
            yield {
                "date": day.date,
                "feature_names": selected_features,
                "target_names": selected_targets,
                "features": values["features"][:, feature_indices].astype(
                    np.float32, copy=True
                ),
                "targets": values["targets"][:, target_indices].astype(
                    np.float32, copy=True
                ),
                "observation_epoch": values["observation_epoch"].copy(),
                "campaign_start_epoch": values["campaign_start_epoch"].copy(),
                "campaign_ordinal": values["campaign_ordinal"].copy(),
                "mint_code": global_codes,
            }
