#!/usr/bin/env python3
"""Train the Strategy 4 Entry Evaluation LightGBM regressors.

The dataset builder, rather than this script, owns the chronological split.
This trainer fails closed if the persisted train/validation/test assignment is
missing, non-chronological, or allows one campaign to cross partitions.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np


DEFAULT_DATASET = Path("data/entry_evaluation_model_v1/training/dataset.npz")
DEFAULT_OUTPUT = Path("data/entry_evaluation_model_v1/training/model_v1")
CANONICAL_TARGETS = ("mfe_30m", "mae_30m", "terminal_return_30m")
TARGET_ALIASES = {
    "mfe_30m": ("mfe_30m", "max_upside_30m", "maximum_upside_30m"),
    "mae_30m": ("mae_30m", "max_downside_30m", "maximum_downside_30m"),
    "terminal_return_30m": ("terminal_return_30m", "return_30m", "terminal_30m"),
}
SPLIT_NAMES = ("train", "validation", "test")
SPLIT_ALIASES = {"train": "train", "validation": "validation", "val": "validation", "test": "test"}
FORBIDDEN_FEATURES = {
    "candidate_episode_id", "episode_id", "run_id", "mint", "symbol", "status",
    "observation_epoch", "observation_start_epoch", "observation_end_epoch", "campaign_id",
}


@dataclass(frozen=True)
class Dataset:
    x: np.ndarray
    y: np.ndarray
    feature_names: list[str]
    target_names: list[str]
    split: np.ndarray
    observation_epoch: np.ndarray
    episode_id: np.ndarray
    sample_weight: np.ndarray
    metadata: list[dict[str, Any]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="Fit a small deterministic plumbing check.")
    return parser.parse_args()


def _json_list(path: Path) -> list[str]:
    value = json.loads(path.read_text())
    if isinstance(value, dict):
        value = value.get("names", value.get("feature_names", value.get("target_names")))
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"expected a JSON string list: {path}")
    return value


def _load_metadata(path: Path, rows: int) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"required metadata is missing: {path}")
    result = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if len(result) != rows:
        raise ValueError(f"metadata has {len(result)} rows; dataset has {rows}")
    return result


def _decode_splits(raw: np.ndarray, directory: Path) -> np.ndarray:
    values = np.asarray(raw)
    if values.dtype.kind in "iu":
        mapping = {0: "train", 1: "validation", 2: "test"}
        names_path = directory / "split_names.json"
        if names_path.exists():
            names_value = json.loads(names_path.read_text())
            if isinstance(names_value, dict):
                mapping = {
                    int(index): SPLIT_ALIASES.get(str(name).lower(), str(name).lower())
                    for index, name in names_value.items()
                }
            elif isinstance(names_value, list) and all(isinstance(name, str) for name in names_value):
                mapping = {
                    index: SPLIT_ALIASES.get(name.lower(), name.lower())
                    for index, name in enumerate(names_value)
                }
            else:
                raise ValueError(f"invalid split-name mapping: {names_path}")
        try:
            return np.asarray([mapping[int(item)] for item in values], dtype="U10")
        except KeyError as exc:
            raise ValueError(f"unknown integer split code: {exc.args[0]}") from exc
    decoded = []
    for item in values:
        name = item.decode() if isinstance(item, bytes) else str(item)
        try:
            decoded.append(SPLIT_ALIASES[name.lower()])
        except KeyError as exc:
            raise ValueError(f"unknown split name: {name}") from exc
    return np.asarray(decoded, dtype="U10")


def load_dataset(path: Path) -> Dataset:
    directory = path.parent
    with np.load(path, allow_pickle=False) as values:
        x_key = "X" if "X" in values else "features"
        y_key = "y" if "y" in values else "targets"
        x = np.asarray(values[x_key], dtype=np.float32)
        y = np.asarray(values[y_key], dtype=np.float32)
        observation_epoch = np.asarray(
            values["observation_epoch"] if "observation_epoch" in values else values["observation_start_epoch"],
            dtype=np.int64,
        )
        if "candidate_episode_id" in values:
            episode_id = np.asarray(values["candidate_episode_id"])
        elif "episode_id" in values:
            episode_id = np.asarray(values["episode_id"])
        else:
            episode_id = np.arange(len(x), dtype=np.int64)
        sample_weight = np.asarray(
            values["sample_weight"] if "sample_weight" in values else np.ones(len(x)), dtype=np.float64
        )
        split_raw = None
        for key in ("split_code", "split_id", "split"):
            if key in values:
                split_raw = np.asarray(values[key])
                break
    if x.ndim != 2 or y.ndim != 2 or len(x) != len(y):
        raise ValueError(f"invalid matrix shapes: X={x.shape}, y={y.shape}")
    feature_names = _json_list(directory / "feature_names.json")
    target_names = _json_list(directory / "target_names.json")
    metadata = _load_metadata(directory / "metadata.jsonl", len(x))
    if split_raw is None:
        if not all("split" in row for row in metadata):
            raise ValueError("dataset has no supplied split; refusing to create a random or implicit split")
        split_raw = np.asarray([row["split"] for row in metadata])
    split = _decode_splits(split_raw, directory)
    if len(feature_names) != x.shape[1] or len(target_names) != y.shape[1]:
        raise ValueError("feature/target name counts do not match matrix widths")
    if not (len(split) == len(observation_epoch) == len(episode_id) == len(sample_weight) == len(x)):
        raise ValueError("row-aligned arrays have inconsistent lengths")
    if not np.isfinite(sample_weight).all() or np.any(sample_weight <= 0):
        raise ValueError("sample_weight must contain finite positive values")
    dataset = Dataset(x, y, feature_names, target_names, split, observation_epoch, episode_id, sample_weight, metadata)
    validate_partitions(dataset)
    return dataset


def validate_partitions(dataset: Dataset) -> None:
    present = set(dataset.split.tolist())
    if present != set(SPLIT_NAMES):
        raise ValueError(f"required splits are {SPLIT_NAMES}; found {sorted(present)}")
    campaign_splits: dict[str, set[str]] = {}
    for index, row in enumerate(dataset.metadata):
        campaign = row.get("campaign_id")
        if campaign in (None, ""):
            raise ValueError(f"metadata row {index} has no campaign_id")
        campaign_splits.setdefault(str(campaign), set()).add(str(dataset.split[index]))
    crossed = [campaign for campaign, splits in campaign_splits.items() if len(splits) > 1]
    if crossed:
        raise ValueError(f"campaigns cross dataset partitions (first five): {crossed[:5]}")
    boundaries = []
    for name in SPLIT_NAMES:
        times = dataset.observation_epoch[dataset.split == name]
        boundaries.append((name, int(times.min()), int(times.max())))
    for left, right in zip(boundaries, boundaries[1:]):
        if left[2] > right[1]:
            raise ValueError(f"partitions are not chronological: {left} then {right}")


def resolve_target_indices(names: list[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for canonical, aliases in TARGET_ALIASES.items():
        matches = [names.index(alias) for alias in aliases if alias in names]
        if not matches:
            raise ValueError(f"required target {canonical!r} missing; accepted aliases: {aliases}")
        result[canonical] = matches[0]
    return result


def signed_log1p(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    return np.sign(values) * np.log1p(np.abs(values))


def inverse_signed_log1p(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    return np.sign(values) * np.expm1(np.abs(values))


def _average_ranks(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(len(values), dtype=np.float64)
    start = 0
    while start < len(values):
        end = start + 1
        while end < len(values) and values[order[end]] == values[order[start]]:
            end += 1
        ranks[order[start:end]] = (start + end - 1) / 2.0
        start = end
    return ranks


def spearman(y_true: np.ndarray, prediction: np.ndarray) -> float | None:
    mask = np.isfinite(y_true) & np.isfinite(prediction)
    if mask.sum() < 2:
        return None
    left, right = _average_ranks(y_true[mask]), _average_ranks(prediction[mask])
    if np.std(left) == 0 or np.std(right) == 0:
        return None
    return float(np.corrcoef(left, right)[0, 1])


def regression_metrics(
    y_true: np.ndarray,
    prediction: np.ndarray,
    weight: np.ndarray | None = None,
) -> dict[str, float | int | None]:
    mask = np.isfinite(y_true) & np.isfinite(prediction)
    error = prediction[mask] - y_true[mask]
    selected_weight = np.ones(len(error)) if weight is None else np.asarray(weight)[mask]
    return {
        "n": int(mask.sum()),
        "mae": float(np.average(np.abs(error), weights=selected_weight)) if len(error) else None,
        "rmse": float(np.sqrt(np.average(error ** 2, weights=selected_weight))) if len(error) else None,
        "spearman": spearman(y_true[mask], prediction[mask]),
    }


def upside_quantiles(
    predicted_upside: np.ndarray,
    truths: dict[str, np.ndarray],
    weight: np.ndarray | None = None,
    bins: int = 10,
) -> list[dict[str, Any]]:
    valid = np.isfinite(predicted_upside)
    order = np.flatnonzero(valid)[np.argsort(predicted_upside[valid], kind="mergesort")]
    groups = np.array_split(order, min(bins, len(order))) if len(order) else []
    output: list[dict[str, Any]] = []
    for number, indices in enumerate(groups, start=1):
        row: dict[str, Any] = {
            "quantile": number,
            "quantile_count": len(groups),
            "n": int(len(indices)),
            "predicted_upside_mean": float(np.mean(predicted_upside[indices])),
        }
        for name, values in truths.items():
            selected = values[indices]
            finite = selected[np.isfinite(selected)]
            row[f"actual_{name}_mean"] = float(np.mean(finite)) if len(finite) else None
            row[f"actual_{name}_median"] = float(np.median(finite)) if len(finite) else None
            if weight is not None:
                valid_values = np.isfinite(selected)
                row[f"actual_{name}_campaign_balanced_mean"] = (
                    float(np.average(selected[valid_values], weights=np.asarray(weight)[indices][valid_values]))
                    if valid_values.any() else None
                )
        output.append(row)
    return output


def _model_parameters(smoke: bool) -> dict[str, Any]:
    return {
        "objective": "regression_l1",
        "n_estimators": 40 if smoke else 500,
        "learning_rate": 0.05 if smoke else 0.035,
        "num_leaves": 15,
        "max_depth": 5,
        "min_child_samples": 10 if smoke else 40,
        "subsample": 0.85,
        "subsample_freq": 1,
        "colsample_bytree": 0.80,
        "reg_alpha": 0.5,
        "reg_lambda": 3.0,
        "random_state": 8302026,
        "deterministic": True,
        "force_col_wise": True,
        "verbosity": -1,
        "n_jobs": 2,
    }


def gain_importance(model: Any, feature_names: list[str], limit: int = 30) -> list[dict[str, Any]]:
    gains = np.asarray(model.booster_.feature_importance(importance_type="gain"), dtype=np.float64)
    order = np.argsort(gains)[::-1]
    return [
        {"feature": feature_names[index], "gain": float(gains[index])}
        for index in order[:limit]
        if gains[index] > 0
    ]


def _smoke_indices(split: np.ndarray) -> np.ndarray:
    limits = {"train": 300, "validation": 100, "test": 100}
    picked: list[int] = []
    for name in SPLIT_NAMES:
        picked.extend(np.flatnonzero(split == name)[: limits[name]].tolist())
    return np.asarray(sorted(picked), dtype=np.int64)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_predictions(
    path: Path,
    dataset: Dataset,
    test_indices: np.ndarray,
    predictions: dict[str, np.ndarray],
    truths: dict[str, np.ndarray],
) -> None:
    with path.open("w", newline="") as handle:
        fieldnames = ["episode_id", "observation_epoch"]
        fieldnames += [f"actual_{name}" for name in CANONICAL_TARGETS]
        fieldnames += [f"predicted_{name}" for name in CANONICAL_TARGETS]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for local_index, source_index in enumerate(test_indices):
            row: dict[str, Any] = {
                "episode_id": dataset.episode_id[source_index],
                "observation_epoch": int(dataset.observation_epoch[source_index]),
            }
            for name in CANONICAL_TARGETS:
                row[f"actual_{name}"] = float(truths[name][local_index])
                row[f"predicted_{name}"] = float(predictions[name][local_index])
            writer.writerow(row)


def main() -> int:
    args = parse_args()
    if args.output_dir.exists() and any(args.output_dir.iterdir()) and not args.replace:
        raise RuntimeError(f"output directory is nonempty: {args.output_dir}; use --replace")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if args.replace:
        for pattern in ("*.joblib", "report.json", "test_predictions.csv"):
            for artifact in args.output_dir.glob(pattern):
                artifact.unlink()

    dataset = load_dataset(args.dataset)
    target_indices = resolve_target_indices(dataset.target_names)
    if args.smoke:
        keep = _smoke_indices(dataset.split)
        dataset = Dataset(
            dataset.x[keep], dataset.y[keep], dataset.feature_names, dataset.target_names,
            dataset.split[keep], dataset.observation_epoch[keep], dataset.episode_id[keep], dataset.sample_weight[keep],
            [dataset.metadata[index] for index in keep],
        )

    train = dataset.split == "train"
    validation = dataset.split == "validation"
    test = dataset.split == "test"
    available = np.isfinite(dataset.x[train]).any(axis=0)
    permitted = np.asarray([name not in FORBIDDEN_FEATURES for name in dataset.feature_names], dtype=bool)
    available &= permitted
    variable = np.zeros(dataset.x.shape[1], dtype=bool)
    variable[available] = np.nanvar(dataset.x[train][:, available], axis=0) > 1e-14
    feature_indices = np.flatnonzero(variable)
    if not len(feature_indices):
        raise ValueError("no finite, variable training features")
    x = dataset.x[:, feature_indices].copy()
    x[np.isinf(x)] = np.nan
    selected_features = [dataset.feature_names[index] for index in feature_indices]

    try:
        import joblib
        import lightgbm as lgb
    except ImportError as exc:
        raise RuntimeError(
            "LightGBM runtime is missing. Install ml_pipeline/requirements-model.lock.txt "
            "into the model environment before training."
        ) from exc

    predictions: dict[str, np.ndarray] = {}
    truths: dict[str, np.ndarray] = {}
    target_reports: dict[str, Any] = {}
    for name in CANONICAL_TARGETS:
        truth = dataset.y[:, target_indices[name]].astype(np.float64)
        if not np.isfinite(truth[train]).all() or not np.isfinite(truth[validation]).all():
            raise ValueError(f"{name} contains non-finite training or validation targets")
        transformed_truth = signed_log1p(truth)
        model = lgb.LGBMRegressor(**_model_parameters(args.smoke))
        callbacks = [] if args.smoke else [lgb.early_stopping(40, verbose=False)]
        model.fit(
            x[train], transformed_truth[train],
            sample_weight=dataset.sample_weight[train],
            eval_set=[(x[validation], transformed_truth[validation])],
            eval_sample_weight=[dataset.sample_weight[validation]],
            eval_metric="l1", callbacks=callbacks,
        )
        prediction = inverse_signed_log1p(model.predict(x[test]))
        validation_prediction = inverse_signed_log1p(model.predict(x[validation]))
        predictions[name] = prediction
        truths[name] = truth[test]
        target_reports[name] = {
            "target_transform": "sign(x) * log1p(abs(x))",
            "validation": regression_metrics(truth[validation], validation_prediction),
            "validation_campaign_balanced": regression_metrics(
                truth[validation], validation_prediction, dataset.sample_weight[validation]
            ),
            "test": regression_metrics(truth[test], prediction),
            "test_campaign_balanced": regression_metrics(truth[test], prediction, dataset.sample_weight[test]),
            "best_iteration": int(getattr(model, "best_iteration_", 0) or _model_parameters(args.smoke)["n_estimators"]),
            "top_gain_features": gain_importance(model, selected_features),
        }
        joblib.dump(
            {
                "model": model, "feature_names": selected_features, "target": name,
                "target_transform": "signed_log1p", "prediction_inverse": "inverse_signed_log1p",
            },
            args.output_dir / f"{name}.joblib", compress=3,
        )

    report = {
        "status": "smoke_complete_not_evidence_of_edge" if args.smoke else "complete_research_only",
        "production_eligible": False,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset.resolve()),
        "dataset_sha256": _sha256(args.dataset),
        "model_family": "LightGBM continuous regression",
        "parameters": _model_parameters(args.smoke),
        "split_source": "dataset_supplied_campaign_safe_chronological",
        "rows": {name: int(np.sum(dataset.split == name)) for name in SPLIT_NAMES},
        "split_epoch_ranges": {
            name: {
                "first": int(dataset.observation_epoch[dataset.split == name].min()),
                "last": int(dataset.observation_epoch[dataset.split == name].max()),
            }
            for name in SPLIT_NAMES
        },
        "features_declared": len(dataset.feature_names),
        "features_used": selected_features,
        "features_excluded": [name for index, name in enumerate(dataset.feature_names) if index not in set(feature_indices)],
        "targets": target_reports,
        "predicted_upside_test_deciles_low_to_high": upside_quantiles(
            predictions["mfe_30m"], truths, weight=dataset.sample_weight[test]
        ),
        "runtime": {"python": platform.python_version(), "numpy": np.__version__, "lightgbm": lgb.__version__},
        "warning": "Test metrics measure ranking/generalization only; they are not captured PnL or production edge.",
    }
    (args.output_dir / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    _write_predictions(args.output_dir / "test_predictions.csv", dataset, np.flatnonzero(test), predictions, truths)
    print(json.dumps({"status": report["status"], "rows": report["rows"], "output": str(args.output_dir)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
