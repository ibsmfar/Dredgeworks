#!/usr/bin/env python3
"""Expanding observation-time walk-forward validation for the frozen v1 model.

The review artifacts are partitioned by source/graduation date, but campaigns can
contain later observations.  This runner first creates one dataset sorted by the
actual causal observation epoch, then performs expanding chronological folds.
Rows whose five-minute labels cross a fold boundary are purged.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np

from train_review_benchmarks import (
    RETURN_BIN_LABELS,
    apply_binary_calibrator,
    apply_temperature,
    binary_calibrator,
    campaign_weights,
    constant_metrics,
    diagnostic_metrics,
    lightgbm_parameters,
    metrics,
    multiclass_temperature,
    predict,
    target_truth,
    weights_for,
    group_keys,
)


SCHEMA_VERSION = "trajectory-walk-forward-v1"
MAX_HORIZON_SECONDS = 300
SOURCE_PARTITIONS = ("train", "validation", "test")
COPY_CHUNK_ROWS = 100_000
CHECKPOINT_ROWS = 500_000
FOLDS = (
    ("fold_01", "2026-08-11", "2026-08-12"),
    ("fold_02", "2026-08-13", "2026-08-14"),
    ("fold_03", "2026-08-15", "2026-08-16"),
    ("fold_04", "2026-08-17", "2026-08-18"),
    ("fold_05", "2026-08-19", "2026-08-20"),
    ("fold_06", "2026-08-21", "2026-08-22"),
    ("fold_07", "2026-08-23", "2026-08-24"),
)
FIELDS = (
    "features", "targets", "observation_epoch", "campaign_start_epoch",
    "campaign_ordinal", "mint_code", "date_code",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir", type=Path,
        default=Path("data/ml_model/review/pre_walk_forward_v1/dataset"),
    )
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path("data/ml_model/walk_forward_v1"),
    )
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def day_epoch(day: str) -> int:
    return int(datetime.fromisoformat(f"{day}T00:00:00+00:00").timestamp())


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


def update_status(path: Path, state: dict[str, Any], **changes: Any) -> None:
    state.update(changes)
    state["updated_at_utc"] = utc_now()
    atomic_json(path, state)


def source_arrays(dataset_dir: Path) -> dict[str, dict[str, np.ndarray]]:
    return {
        partition: {
            field: np.load(dataset_dir / f"{partition}_{field}.npy", mmap_mode="r")
            for field in FIELDS
        }
        for partition in SOURCE_PARTITIONS
    }


def sorted_specs(rows: int, feature_count: int, target_count: int) -> dict[str, tuple[Any, tuple[int, ...]]]:
    return {
        "features": (np.float32, (rows, feature_count)),
        "targets": (np.float32, (rows, target_count)),
        "observation_epoch": (np.int64, (rows,)),
        "campaign_start_epoch": (np.int64, (rows,)),
        "campaign_ordinal": (np.int16, (rows,)),
        "mint_code": (np.int32, (rows,)),
        "date_code": (np.int16, (rows,)),
    }


def open_sorted_arrays(
    root: Path, rows: int, feature_count: int, target_count: int, mode: str
) -> dict[str, np.memmap]:
    root.mkdir(parents=True, exist_ok=True)
    result: dict[str, np.memmap] = {}
    for field, (dtype, shape) in sorted_specs(rows, feature_count, target_count).items():
        path = root / f"observation_sorted_{field}.npy"
        result[field] = np.lib.format.open_memmap(path, mode=mode, dtype=dtype, shape=shape)
    return result


def gather_source_rows(
    sources: dict[str, dict[str, np.ndarray]], offsets: dict[str, tuple[int, int]],
    field: str, global_indices: np.ndarray,
) -> np.ndarray:
    exemplar = sources[SOURCE_PARTITIONS[0]][field]
    result = np.empty((len(global_indices), *exemplar.shape[1:]), dtype=exemplar.dtype)
    assigned = np.zeros(len(global_indices), dtype=bool)
    for partition in SOURCE_PARTITIONS:
        lower, upper = offsets[partition]
        mask = (global_indices >= lower) & (global_indices < upper)
        if mask.any():
            local = global_indices[mask] - lower
            result[mask] = sources[partition][field][local]
            assigned[mask] = True
    if not assigned.all():
        raise RuntimeError(f"source gather failed for {field}")
    return result


def prepare_observation_sorted_dataset(
    dataset_dir: Path, output_dir: Path, plan: dict[str, Any],
    status_path: Path, status: dict[str, Any],
) -> Path:
    root = output_dir / "observation_sorted_dataset"
    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        if (
            manifest.get("status") == "complete"
            and manifest.get("source_plan_sha256") == plan["plan_sha256"]
            and manifest.get("sort_key") == "observation_epoch"
        ):
            return root

    sources = source_arrays(dataset_dir)
    lengths = {name: len(sources[name]["features"]) for name in SOURCE_PARTITIONS}
    offsets: dict[str, tuple[int, int]] = {}
    cursor = 0
    for partition in SOURCE_PARTITIONS:
        offsets[partition] = (cursor, cursor + lengths[partition])
        cursor += lengths[partition]
    rows = cursor
    feature_count = len(plan["features"])
    target_count = len(plan["targets"])

    epochs = np.concatenate([
        np.asarray(sources[name]["observation_epoch"], dtype=np.int64)
        for name in SOURCE_PARTITIONS
    ])
    order = np.argsort(epochs, kind="stable")
    del epochs

    checkpoint_path = root / "checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text()) if checkpoint_path.is_file() else {
        "source_plan_sha256": plan["plan_sha256"], "completed_rows": 0,
    }
    if checkpoint.get("source_plan_sha256") != plan["plan_sha256"]:
        raise RuntimeError("sorted-dataset checkpoint belongs to a different source plan")
    completed = int(checkpoint.get("completed_rows", 0))
    mode = "r+" if completed else "w+"
    arrays = open_sorted_arrays(root, rows, feature_count, target_count, mode)

    update_status(
        status_path, status, phase="preparing_observation_sorted_dataset",
        dataset_rows=rows, dataset_completed_rows=completed,
    )
    last_checkpoint = completed
    for start in range(completed, rows, COPY_CHUNK_ROWS):
        end = min(start + COPY_CHUNK_ROWS, rows)
        indices = order[start:end]
        for field in FIELDS:
            arrays[field][start:end] = gather_source_rows(sources, offsets, field, indices)
        if end - last_checkpoint >= CHECKPOINT_ROWS or end == rows:
            for array in arrays.values():
                array.flush()
            checkpoint["completed_rows"] = end
            checkpoint["updated_at_utc"] = utc_now()
            atomic_json(checkpoint_path, checkpoint)
            update_status(
                status_path, status, dataset_completed_rows=end,
                last_progress_at_utc=utc_now(),
            )
            print(json.dumps({"event": "dataset_progress", "completed_rows": end, "rows": rows}), flush=True)
            last_checkpoint = end

    if not np.all(np.asarray(arrays["observation_epoch"][1:]) >= np.asarray(arrays["observation_epoch"][:-1])):
        raise RuntimeError("observation-sorted dataset is not monotonic")
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "status": "complete",
        "created_at_utc": utc_now(),
        "source_plan_sha256": plan["plan_sha256"],
        "sort_key": "observation_epoch",
        "rows": rows,
        "feature_count": feature_count,
        "target_count": target_count,
        "minimum_observation_epoch": int(arrays["observation_epoch"][0]),
        "maximum_observation_epoch": int(arrays["observation_epoch"][-1]),
        "source_partition_rows": lengths,
    }
    atomic_json(manifest_path, manifest)
    checkpoint_path.unlink(missing_ok=True)
    del arrays, sources, order
    gc.collect()
    return root


def load_sorted_arrays(root: Path) -> dict[str, np.ndarray]:
    return {
        field: np.load(root / f"observation_sorted_{field}.npy", mmap_mode="r")
        for field in FIELDS
    }


def slice_arrays(arrays: dict[str, np.ndarray], start: int, end: int) -> dict[str, np.ndarray]:
    return {field: values[start:end] for field, values in arrays.items()}


def calibration_metadata(calibration: Any, terminal: bool) -> dict[str, Any]:
    if terminal:
        return {"method": "multiclass_temperature", "temperature": float(calibration)}
    if calibration is None:
        return {"method": "identity_single_class_validation"}
    return {
        "method": "binary_logit_platt",
        "coefficient": float(calibration.coef_[0, 0]),
        "intercept": float(calibration.intercept_[0]),
    }


def safe_metrics(truth: np.ndarray, probability: np.ndarray, terminal: bool) -> dict[str, Any]:
    if not len(truth):
        return {"rows": 0}
    return {"rows": int(len(truth)), **metrics(truth, probability, terminal)}


def cohort_metrics(
    truth: np.ndarray, probability: np.ndarray, terminal: bool,
    test: dict[str, np.ndarray], seen_mints: np.ndarray,
) -> dict[str, Any]:
    initial = np.asarray(test["campaign_ordinal"]) == 0
    unseen = ~np.isin(np.asarray(test["mint_code"]), seen_mints)
    return {
        "initial_launch": safe_metrics(truth[initial], probability[initial], terminal),
        "resurgence": safe_metrics(truth[~initial], probability[~initial], terminal),
        "unseen_mint": safe_metrics(truth[unseen], probability[unseen], terminal),
        "seen_mint": safe_metrics(truth[~unseen], probability[~unseen], terminal),
    }


def fold_slices(epochs: np.ndarray, validation_day: str, test_day: str) -> dict[str, tuple[int, int]]:
    validation_start = day_epoch(validation_day)
    test_start = day_epoch(test_day)
    test_end = test_start + 86_400
    values = np.asarray(epochs)
    return {
        "train": (0, int(np.searchsorted(values, validation_start - MAX_HORIZON_SECONDS, side="left"))),
        "validation": (
            int(np.searchsorted(values, validation_start, side="left")),
            int(np.searchsorted(values, test_start - MAX_HORIZON_SECONDS, side="left")),
        ),
        "test": (
            int(np.searchsorted(values, test_start, side="left")),
            int(np.searchsorted(values, test_end - MAX_HORIZON_SECONDS, side="left")),
        ),
    }


def fit_fold(
    fold_name: str, validation_day: str, test_day: str,
    arrays: dict[str, np.ndarray], plan: dict[str, Any], output_dir: Path,
    status_path: Path, status: dict[str, Any], smoke: bool,
) -> dict[str, Any]:
    slices = fold_slices(arrays["observation_epoch"], validation_day, test_day)
    train = slice_arrays(arrays, *slices["train"])
    validation = slice_arrays(arrays, *slices["validation"])
    test = slice_arrays(arrays, *slices["test"])
    if min(len(train["features"]), len(validation["features"]), len(test["features"])) == 0:
        raise RuntimeError(f"empty partition in {fold_name}: {slices}")

    if smoke:
        train = slice_arrays(train, max(0, len(train["features"]) - 200_000), len(train["features"]))
        validation = slice_arrays(validation, 0, min(50_000, len(validation["features"])))
        test = slice_arrays(test, 0, min(50_000, len(test["features"])))

    fold_dir = output_dir / "folds" / fold_name
    fold_dir.mkdir(parents=True, exist_ok=True)
    report_path = fold_dir / "report.partial.json"
    report: dict[str, Any] = json.loads(report_path.read_text()) if report_path.is_file() else {
        "fold": fold_name,
        "validation_day": validation_day,
        "test_day": test_day,
        "purge_seconds": MAX_HORIZON_SECONDS,
        "slices": {key: list(value) for key, value in slices.items()},
        "rows": {
            "train": int(len(train["features"])),
            "validation": int(len(validation["features"])),
            "test": int(len(test["features"])),
        },
        "observation_ranges": {
            name: [
                datetime.fromtimestamp(int(part["observation_epoch"][0]), timezone.utc).isoformat(),
                datetime.fromtimestamp(int(part["observation_epoch"][-1]), timezone.utc).isoformat(),
            ]
            for name, part in (("train", train), ("validation", validation), ("test", test))
        },
        "targets": {},
    }

    unique, counts, normalizer = campaign_weights(train)
    train_keys = group_keys(train, 0, len(train["features"]))
    sample_weight = weights_for(train_keys, unique, counts, normalizer)
    del train_keys, unique, counts
    seen_mints = np.unique(np.asarray(train["mint_code"]))
    report["counts"] = {
        "train_campaigns": int(len(np.unique(group_keys(train, 0, len(train["features"]))))),
        "train_mints": int(len(seen_mints)),
        "validation_mints": int(len(np.unique(np.asarray(validation["mint_code"])))),
        "test_mints": int(len(np.unique(np.asarray(test["mint_code"])))),
        "test_unseen_mints": int(len(np.setdiff1d(np.unique(np.asarray(test["mint_code"])), seen_mints))),
    }

    targets = list(plan["targets"])
    if smoke:
        targets = ["mfe_p50_30s"]
    for name in targets:
        artifact_path = fold_dir / "models" / f"{name}.joblib"
        prediction_path = fold_dir / "predictions" / f"{name}.npz"
        if name in report["targets"] and artifact_path.is_file() and prediction_path.is_file():
            print(json.dumps({"event": "target_skip", "fold": fold_name, "target": name}), flush=True)
            continue
        column = list(plan["targets"]).index(name)
        terminal = name.startswith("terminal_return_")
        parameters = {
            key: value for key, value in lightgbm_parameters(terminal).items()
            if value is not None
        }
        if smoke:
            parameters["n_estimators"] = 10
            parameters["n_jobs"] = 2
        update_status(
            status_path, status, phase="training", fold=fold_name, target=name,
            fold_rows=report["rows"], last_progress_at_utc=utc_now(),
        )
        print(json.dumps({"event": "target_start", "fold": fold_name, "target": name}), flush=True)
        train_truth = target_truth(np.asarray(train["targets"][:, column]), name)
        validation_truth = target_truth(np.asarray(validation["targets"][:, column]), name)
        test_truth = target_truth(np.asarray(test["targets"][:, column]), name)
        model = lgb.LGBMClassifier(**parameters)
        model.fit(
            train["features"], train_truth, sample_weight=sample_weight,
            feature_name=list(plan["features"]),
        )
        validation_probability = predict(model, validation["features"], None, None, terminal)
        test_probability = predict(model, test["features"], None, None, terminal)
        if terminal:
            calibration = multiclass_temperature(validation_probability, validation_truth)
            validation_probability = apply_temperature(validation_probability, calibration)
            test_probability = apply_temperature(test_probability, calibration)
        else:
            calibration = binary_calibrator(validation_probability, validation_truth)
            validation_probability = apply_binary_calibrator(calibration, validation_probability)
            test_probability = apply_binary_calibrator(calibration, test_probability)

        target_report = {
            "terminal": terminal,
            "configuration": parameters,
            "calibration": calibration_metadata(calibration, terminal),
            "constant_test": constant_metrics(train_truth, test_truth, terminal),
            "validation": metrics(validation_truth, validation_probability, terminal),
            "test": metrics(test_truth, test_probability, terminal),
            "test_cohorts": cohort_metrics(test_truth, test_probability, terminal, test, seen_mints),
        }
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        prediction_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({"model": model, "calibration": calibration}, artifact_path, compress=3)
        np.savez_compressed(
            prediction_path,
            observation_epoch=np.asarray(test["observation_epoch"]),
            mint_code=np.asarray(test["mint_code"]),
            campaign_start_epoch=np.asarray(test["campaign_start_epoch"]),
            campaign_ordinal=np.asarray(test["campaign_ordinal"]),
            truth=test_truth,
            probability=np.asarray(test_probability, dtype=np.float32),
        )
        report["targets"][name] = target_report
        atomic_json(report_path, report)
        update_status(
            status_path, status,
            completed_target_fits=int(status.get("completed_target_fits", 0)) + 1,
            last_progress_at_utc=utc_now(),
        )
        print(json.dumps({"event": "target_complete", "fold": fold_name, "target": name}), flush=True)
        del model, train_truth, validation_truth, test_truth
        del validation_probability, test_probability, calibration
        gc.collect()

    final_path = fold_dir / "report.json"
    atomic_json(final_path, report)
    report_path.unlink(missing_ok=True)
    return report


def aggregate_reports(reports: list[dict[str, Any]], targets: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {"folds": len(reports), "targets": {}}
    for name in targets:
        terminal = name.startswith("terminal_return_")
        primary = "log_loss" if terminal else "average_precision"
        values = np.asarray([report["targets"][name]["test"][primary] for report in reports])
        constants = np.asarray([report["targets"][name]["constant_test"][primary] for report in reports])
        wins = values < constants if terminal else values > constants
        result["targets"][name] = {
            "primary_metric": primary,
            "fold_values": values.tolist(),
            "constant_fold_values": constants.tolist(),
            "mean": float(values.mean()),
            "standard_deviation": float(values.std()),
            "minimum": float(values.min()),
            "maximum": float(values.max()),
            "constant_mean": float(constants.mean()),
            "beats_constant_folds": int(wins.sum()),
            "fold_count": int(len(values)),
        }
    return result


def write_summary(path: Path, aggregate: dict[str, Any]) -> None:
    lines = [
        "# Observation-time walk-forward validation", "",
        "Every fold trains on earlier observations, calibrates on the next UTC day,",
        "tests on the following UTC day, and purges five minutes at boundaries.", "",
        "| Target | Metric | Fold mean | Fold std | Constant mean | Wins |", 
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, row in aggregate["targets"].items():
        lines.append(
            f"| {name} | {row['primary_metric']} | {row['mean']:.6f} | "
            f"{row['standard_deviation']:.6f} | {row['constant_mean']:.6f} | "
            f"{row['beats_constant_folds']}/{row['fold_count']} |"
        )
    lines.extend((
        "", "This is predictive validation, not an execution-PnL claim.",
        "Source/graduation-date partitions were not used as temporal folds because",
        "their resurgence rows extend into later observation dates.", "",
    ))
    path.write_text("\n".join(lines))


def run(args: argparse.Namespace) -> int:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    job_output_dir = args.output_dir / "smoke" if args.smoke else args.output_dir
    job_output_dir.mkdir(parents=True, exist_ok=True)
    status_path = job_output_dir / "status.json"
    status: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "starting",
        "mode": "smoke" if args.smoke else "full",
        "pid": os.getpid(),
        "started_at_utc": utc_now(),
        "updated_at_utc": utc_now(),
        "last_progress_at_utc": utc_now(),
        "completed_target_fits": 0,
        "probe_interval_seconds": 300,
    }
    atomic_json(status_path, status)
    try:
        plan = json.loads((args.dataset_dir / "plan.json").read_text())
        complete = json.loads((args.dataset_dir / "complete.manifest.json").read_text())
        if complete.get("plan_sha256") != plan.get("plan_sha256"):
            raise RuntimeError("source dataset completion does not match frozen plan")
        sorted_root = prepare_observation_sorted_dataset(
            args.dataset_dir, args.output_dir, plan, status_path, status,
        )
        arrays = load_sorted_arrays(sorted_root)
        folds = FOLDS[:1] if args.smoke else FOLDS
        reports: list[dict[str, Any]] = []
        update_status(status_path, status, status="running", phase="walk_forward")
        for index, (fold_name, validation_day, test_day) in enumerate(folds, start=1):
            report = fit_fold(
                fold_name, validation_day, test_day, arrays, plan, job_output_dir,
                status_path, status, args.smoke,
            )
            reports.append(report)
            update_status(
                status_path, status, completed_folds=index,
                last_progress_at_utc=utc_now(),
            )
        if args.smoke:
            update_status(status_path, status, status="complete", phase="smoke_complete")
            return 0
        aggregate = aggregate_reports(reports, list(plan["targets"]))
        final = {
            "schema_version": SCHEMA_VERSION,
            "created_at_utc": utc_now(),
            "source_plan_sha256": plan["plan_sha256"],
            "feature_count": len(plan["features"]),
            "target_count": len(plan["targets"]),
            "fold_contract": [
                {"fold": name, "validation_day": validation, "test_day": test}
                for name, validation, test in FOLDS
            ],
            "purge_seconds": MAX_HORIZON_SECONDS,
            "aggregate": aggregate,
            "warning": "Predictive walk-forward evidence only; not execution edge.",
        }
        atomic_json(job_output_dir / "report.json", final)
        write_summary(job_output_dir / "SUMMARY.md", aggregate)
        update_status(status_path, status, status="complete", phase="complete")
        return 0
    except Exception as error:
        update_status(
            status_path, status, status="failed", phase="failed",
            error_type=type(error).__name__, error=str(error),
            traceback=traceback.format_exc(),
        )
        raise


def main() -> int:
    return run(parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
