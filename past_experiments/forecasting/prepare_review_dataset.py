#!/usr/bin/env python3
"""Build and audit a resumable, memory-mapped pre-walk-forward dataset.

The immutable daily artifacts remain untouched. The newest five days are hash
and contract verified but are not opened for feature or label inspection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from review_training_policy import (
    ALL_DATES,
    POLICY_VERSION,
    SELECTED_TARGETS,
    TEST_DATES,
    TRAIN_DATES,
    UNTOUCHED_HOLDOUT_DATES,
    VALIDATION_DATES,
    approved_features,
    excluded_features,
)


PARTITIONS = {
    "train": TRAIN_DATES,
    "validation": VALIDATION_DATES,
    "test": TEST_DATES,
}
REQUIRED_ARRAYS = {
    "features", "targets", "observation_epoch", "campaign_start_epoch",
    "campaign_ordinal", "mint_code",
}
MAX_UNREVIEWED_UNSUPPORTED_RATE = 0.10


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daily-root", type=Path, default=Path("data/ml_model/daily"))
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path("data/ml_model/review/pre_walk_forward_v1/dataset"),
    )
    parser.add_argument("--verify-hashes", action="store_true")
    return parser.parse_args()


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


def load_source_contract(daily_root: Path) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    manifests: dict[str, dict[str, Any]] = {}
    feature_contract: list[str] | None = None
    target_contract: list[str] | None = None
    fingerprint: str | None = None
    for day in ALL_DATES:
        artifact = daily_root / day / "trajectory_v3_usd.npz"
        manifest_path = artifact.with_suffix(".manifest.json")
        if not artifact.is_file() or not manifest_path.is_file():
            raise RuntimeError(f"model-ready day is missing: {day}")
        manifest = json.loads(manifest_path.read_text())
        if int(manifest.get("rows", 0)) <= 0:
            raise RuntimeError(f"invalid row count for {day}")
        if feature_contract is None:
            feature_contract = list(manifest["feature_names"])
            target_contract = list(manifest["target_names"])
            fingerprint = str(manifest["contract_fingerprint"])
        if manifest["feature_names"] != feature_contract:
            raise RuntimeError(f"feature contract drift on {day}")
        if manifest["target_names"] != target_contract:
            raise RuntimeError(f"target contract drift on {day}")
        if str(manifest["contract_fingerprint"]) != fingerprint:
            raise RuntimeError(f"contract fingerprint drift on {day}")
        manifests[day] = {
            "artifact": artifact,
            "manifest_path": manifest_path,
            "manifest": manifest,
        }
    assert feature_contract is not None and target_contract is not None
    return manifests, feature_contract, target_contract


def build_plan(
    manifests: dict[str, dict[str, Any]], features: list[str], targets: list[str]
) -> dict[str, Any]:
    source_rows = {
        day: int(item["manifest"]["rows"]) for day, item in manifests.items()
    }
    value = {
        "policy_version": POLICY_VERSION,
        "features": features,
        "targets": targets,
        "partitions": {name: list(days) for name, days in PARTITIONS.items()},
        "untouched_holdout_dates": list(UNTOUCHED_HOLDOUT_DATES),
        "source_rows": source_rows,
        "source_artifact_hashes": {
            day: str(item["manifest"].get("artifact_sha256", ""))
            for day, item in manifests.items()
        },
    }
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    value["plan_sha256"] = hashlib.sha256(encoded).hexdigest()
    return value


def allocate_partition(
    output_dir: Path, name: str, rows: int, feature_count: int, target_count: int
) -> dict[str, np.memmap]:
    output_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "features": (np.float32, (rows, feature_count)),
        "targets": (np.float32, (rows, target_count)),
        "observation_epoch": (np.int64, (rows,)),
        "campaign_start_epoch": (np.int64, (rows,)),
        "campaign_ordinal": (np.int16, (rows,)),
        "mint_code": (np.int32, (rows,)),
        "date_code": (np.int16, (rows,)),
    }
    result: dict[str, np.memmap] = {}
    for field, (dtype, shape) in specs.items():
        path = output_dir / f"{name}_{field}.npy"
        mode = "r+" if path.exists() else "w+"
        array = np.lib.format.open_memmap(path, mode=mode, dtype=dtype, shape=shape)
        if tuple(array.shape) != tuple(shape) or array.dtype != np.dtype(dtype):
            raise RuntimeError(f"existing memmap contract mismatch: {path}")
        result[field] = array
    return result


def duplicate_row_count(mints: np.ndarray, starts: np.ndarray, epochs: np.ndarray) -> int:
    keys = np.empty(len(epochs), dtype=[("m", "<i8"), ("s", "<i8"), ("e", "<i8")])
    keys["m"] = mints
    keys["s"] = starts
    keys["e"] = epochs
    return int(len(keys) - len(np.unique(keys)))


def main() -> int:
    args = parse_args()
    manifests, declared_features, declared_targets = load_source_contract(args.daily_root)
    features = list(approved_features(declared_features))
    targets = list(SELECTED_TARGETS)
    missing_targets = sorted(set(targets) - set(declared_targets))
    if missing_targets:
        raise RuntimeError(f"selected targets absent from source: {missing_targets}")
    plan = build_plan(manifests, features, targets)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plan_path = args.output_dir / "plan.json"
    if plan_path.exists():
        existing = json.loads(plan_path.read_text())
        if existing.get("plan_sha256") != plan["plan_sha256"]:
            raise RuntimeError("existing review dataset uses a different plan")
    else:
        atomic_json(plan_path, plan)

    # Holdout validation deliberately checks only identity, hashes, and schema.
    source_audit: dict[str, Any] = {}
    for day in ALL_DATES:
        item = manifests[day]
        expected = str(item["manifest"].get("artifact_sha256", ""))
        observed = sha256_file(item["artifact"]) if args.verify_hashes else None
        if observed is not None and expected and observed != expected:
            raise RuntimeError(f"artifact checksum mismatch on {day}")
        source_audit[day] = {
            "rows": int(item["manifest"]["rows"]),
            "artifact_sha256": expected,
            "hash_verified_now": observed is not None,
            "role": "untouched_holdout" if day in UNTOUCHED_HOLDOUT_DATES else "development",
            "source_quality": item["manifest"].get("source_quality"),
        }
        unsupported_rate = float(
            (item["manifest"].get("source_quality") or {}).get("unsupported_rate", 0.0)
        )
        if unsupported_rate > MAX_UNREVIEWED_UNSUPPORTED_RATE:
            raise RuntimeError(
                f"source-quality review required for {day}: unsupported_rate="
                f"{unsupported_rate:.6f} exceeds {MAX_UNREVIEWED_UNSUPPORTED_RATE:.2f}"
            )

    all_mints = sorted({
        str(mint)
        for day in ALL_DATES
        for mint in manifests[day]["manifest"]["mints"]
    })
    global_mint_code = {mint: index for index, mint in enumerate(all_mints)}
    feature_indices = [declared_features.index(name) for name in features]
    target_indices = [declared_targets.index(name) for name in targets]
    day_codes = {day: index for index, day in enumerate(ALL_DATES)}
    checkpoint_path = args.output_dir / "checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text()) if checkpoint_path.exists() else {
        "plan_sha256": plan["plan_sha256"], "completed_days": [], "day_audits": {}
    }
    if checkpoint.get("plan_sha256") != plan["plan_sha256"]:
        raise RuntimeError("review checkpoint does not match plan")

    for partition, days in PARTITIONS.items():
        total_rows = sum(int(manifests[day]["manifest"]["rows"]) for day in days)
        arrays = allocate_partition(args.output_dir, partition, total_rows, len(features), len(targets))
        offsets: dict[str, tuple[int, int]] = {}
        cursor = 0
        for day in days:
            rows = int(manifests[day]["manifest"]["rows"])
            offsets[day] = (cursor, cursor + rows)
            cursor += rows
        for day in days:
            if day in checkpoint["completed_days"]:
                continue
            start, end = offsets[day]
            item = manifests[day]
            local_mints = [str(value) for value in item["manifest"]["mints"]]
            with np.load(item["artifact"]) as source:
                if set(source.files) != REQUIRED_ARRAYS:
                    raise RuntimeError(f"unexpected source arrays on {day}: {source.files}")
                if any(len(source[name]) != end - start for name in REQUIRED_ARRAYS):
                    raise RuntimeError(f"source row mismatch on {day}")
                selected_x = source["features"][:, feature_indices].astype(np.float32, copy=False)
                selected_y = source["targets"][:, target_indices].astype(np.float32, copy=False)
                local_codes = source["mint_code"].astype(np.int64, copy=False)
                mapped_codes = np.fromiter(
                    (global_mint_code[local_mints[int(code)]] for code in local_codes),
                    dtype=np.int32, count=len(local_codes),
                )
                duplicates = duplicate_row_count(
                    mapped_codes, source["campaign_start_epoch"], source["observation_epoch"]
                )
                if duplicates:
                    raise RuntimeError(f"duplicate causal rows on {day}: {duplicates}")
                if not np.isfinite(selected_y).all():
                    raise RuntimeError(f"non-finite selected targets on {day}")
                for column, name in enumerate(targets):
                    if name.startswith(("mfe_p50_", "mae_m20_")):
                        values = np.unique(selected_y[:, column])
                        if not set(values.tolist()).issubset({0.0, 1.0}):
                            raise RuntimeError(f"non-binary event target {name} on {day}: {values}")
                arrays["features"][start:end] = selected_x
                arrays["targets"][start:end] = selected_y
                arrays["observation_epoch"][start:end] = source["observation_epoch"]
                arrays["campaign_start_epoch"][start:end] = source["campaign_start_epoch"]
                arrays["campaign_ordinal"][start:end] = source["campaign_ordinal"]
                arrays["mint_code"][start:end] = mapped_codes
                arrays["date_code"][start:end] = day_codes[day]
                checkpoint["day_audits"][day] = {
                    "rows": end - start,
                    "duplicate_rows": duplicates,
                    "finite_feature_fraction": float(np.isfinite(selected_x).mean()),
                    "event_prevalence": {
                        name: float(selected_y[:, index].mean())
                        for index, name in enumerate(targets)
                        if name.startswith(("mfe_p50_", "mae_m20_"))
                    },
                }
            for array in arrays.values():
                array.flush()
            checkpoint["completed_days"].append(day)
            atomic_json(checkpoint_path, checkpoint)
            print(json.dumps({"status": "prepared", "partition": partition, "date": day, "rows": end-start}), flush=True)
        del arrays

    train_x = np.load(args.output_dir / "train_features.npy", mmap_mode="r")
    finite_count = np.zeros(len(features), dtype=np.int64)
    missing_count = np.zeros(len(features), dtype=np.int64)
    minimum = np.full(len(features), math.inf, dtype=np.float64)
    maximum = np.full(len(features), -math.inf, dtype=np.float64)
    for start in range(0, len(train_x), 100_000):
        values = np.asarray(train_x[start:start+100_000])
        finite = np.isfinite(values)
        finite_count += finite.sum(axis=0)
        missing_count += (~finite).sum(axis=0)
        # Do not let an all-missing chunk poison the global min/max with NaN.
        # Only columns containing a finite value in this chunk participate.
        present = finite.any(axis=0)
        if present.any():
            selected = values[:, present]
            selected_finite = finite[:, present]
            with np.errstate(all="ignore"):
                chunk_min = np.nanmin(np.where(selected_finite, selected, np.nan), axis=0)
                chunk_max = np.nanmax(np.where(selected_finite, selected, np.nan), axis=0)
            minimum[present] = np.minimum(minimum[present], chunk_min)
            maximum[present] = np.maximum(maximum[present], chunk_max)
    all_missing = [features[i] for i, count in enumerate(finite_count) if count == 0]
    if all_missing:
        raise RuntimeError(f"approved training features are entirely missing: {all_missing}")
    constant = [
        features[i] for i in range(len(features))
        if finite_count[i] and abs(maximum[i] - minimum[i]) <= 1e-14
    ]
    audit = {
        "schema_version": "pre-walk-forward-review-audit-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "ready_for_baseline_benchmarks_not_walk_forward",
        "plan_sha256": plan["plan_sha256"],
        "features_selected": features,
        "features_excluded": list(excluded_features(declared_features)),
        "experimental_features_included": ["hour_sin", "hour_cos"],
        "targets_selected": targets,
        "partition_rows": {
            name: sum(int(manifests[day]["manifest"]["rows"]) for day in days)
            for name, days in PARTITIONS.items()
        },
        "untouched_holdout": {
            "dates": list(UNTOUCHED_HOLDOUT_DATES),
            "opened_for_feature_or_label_audit": False,
        },
        "all_missing_training_features": all_missing,
        "constant_training_features": constant,
        "feature_missing_fraction_train": {
            name: float(missing_count[index] / len(train_x))
            for index, name in enumerate(features)
        },
        "source_audit": source_audit,
        "day_audits": checkpoint["day_audits"],
        "warnings": [
            "The initial launch concentration field is an operational concentration proxy, not proof of formal bundle membership.",
            "Time-of-day features are retained only as experimental candidates for later ablation.",
            "No untouched-holdout feature distributions or labels were inspected.",
        ],
    }
    atomic_json(args.output_dir / "audit.json", audit)
    atomic_json(args.output_dir / "complete.manifest.json", {
        "status": "complete", "plan_sha256": plan["plan_sha256"],
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "audit": str((args.output_dir / "audit.json").resolve()),
    })
    print(json.dumps({
        "status": "complete", "features": len(features), "targets": len(targets),
        "partition_rows": audit["partition_rows"], "holdout_days": list(UNTOUCHED_HOLDOUT_DATES),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
