#!/usr/bin/env python3
"""Train a fixed, auditable LightGBM challenger on the trajectory-v3 dataset.

This is deliberately a single predeclared configuration, not a hyperparameter
search.  Calibration uses only the chronological validation partition; final
metrics use the untouched chronological test partition.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
from joblib import Parallel, delayed, parallel_backend
from scipy.optimize import minimize_scalar
from sklearn.linear_model import LogisticRegression

from train_trajectory_logistic_v2 import (
    RETURN_BIN_EDGES,
    RETURN_BIN_LABELS,
    balanced_weights,
    binary_metrics,
    campaign_groups,
    chronological_masks,
    constant_binary_metrics,
    constant_multiclass_metrics,
    decision_proxy_metrics,
    multiclass_metrics,
)


MODEL_VERSION = "trajectory_lightgbm_v3_aug24_usd_challenger"
DEFAULT_DATASET = Path("data/ml_model/trajectory_v3_aug24_usd.npz")
DEFAULT_OUTPUT = Path("data/ml_model/models/trajectory_lightgbm_v3_aug24_usd_challenger")
HORIZONS = (30, 60, 120, 300)
CLASSES = len(RETURN_BIN_LABELS)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def model_parameters(objective: str) -> dict[str, Any]:
    params: dict[str, Any] = {
        "objective": objective,
        "n_estimators": 500,
        "learning_rate": 0.04,
        "num_leaves": 15,
        "max_depth": 5,
        "min_child_samples": 200,
        "subsample": 0.80,
        "subsample_freq": 1,
        "colsample_bytree": 0.80,
        "reg_alpha": 1.0,
        "reg_lambda": 5.0,
        "random_state": 8272026,
        "deterministic": True,
        "force_col_wise": True,
        "verbosity": -1,
        "n_jobs": 2,
    }
    if objective == "multiclass":
        params["num_class"] = CLASSES
    return params


def complete_probabilities(model: lgb.LGBMClassifier, matrix: np.ndarray) -> np.ndarray:
    partial = model.predict_proba(matrix)
    if partial.ndim == 1:
        partial = np.column_stack((1.0 - partial, partial))
    output = np.full((len(matrix), CLASSES), 1e-12, dtype=np.float64)
    for index, class_value in enumerate(model.classes_):
        output[:, int(class_value)] = partial[:, index]
    output /= output.sum(axis=1, keepdims=True)
    return output


def temperature_calibrate(
    validation_probability: np.ndarray,
    validation_truth: np.ndarray,
    test_probability: np.ndarray,
) -> tuple[np.ndarray, float]:
    validation_logits = np.log(np.clip(validation_probability, 1e-12, 1.0))
    test_logits = np.log(np.clip(test_probability, 1e-12, 1.0))

    def transform(logits: np.ndarray, temperature: float) -> np.ndarray:
        scaled = logits / temperature
        scaled -= scaled.max(axis=1, keepdims=True)
        values = np.exp(scaled)
        return values / values.sum(axis=1, keepdims=True)

    def objective(temperature: float) -> float:
        probability = transform(validation_logits, temperature)
        return float(-np.log(np.clip(
            probability[np.arange(len(validation_truth)), validation_truth], 1e-12, 1.0
        )).mean())

    fitted = minimize_scalar(objective, bounds=(0.25, 5.0), method="bounded")
    if not fitted.success:
        raise RuntimeError(f"temperature calibration failed: {fitted.message}")
    return transform(test_logits, float(fitted.x)), float(fitted.x)


def platt_calibrate(
    validation_probability: np.ndarray,
    validation_truth: np.ndarray,
    test_probability: np.ndarray,
) -> tuple[np.ndarray, LogisticRegression]:
    def logit(values: np.ndarray) -> np.ndarray:
        clipped = np.clip(values, 1e-7, 1.0 - 1e-7)
        return np.log(clipped / (1.0 - clipped)).reshape(-1, 1)

    calibrator = LogisticRegression(solver="lbfgs", C=1e6, max_iter=500)
    calibrator.fit(logit(validation_probability), validation_truth)
    return calibrator.predict_proba(logit(test_probability))[:, 1], calibrator


def importance(model: lgb.LGBMClassifier, names: list[str]) -> list[dict[str, Any]]:
    values = model.booster_.feature_importance(importance_type="gain")
    order = np.argsort(values)[::-1][:25]
    return [
        {"feature": names[index], "gain": float(values[index])}
        for index in order if values[index] > 0
    ]


def fit_horizon(
    horizon: int,
    x: np.ndarray,
    y: np.ndarray,
    target_names: list[str],
    selected_names: list[str],
    train: np.ndarray,
    validation: np.ndarray,
    test: np.ndarray,
    train_weights: np.ndarray,
    test_weights: np.ndarray,
) -> tuple[dict[str, Any], dict[str, Any]]:
    def target(name: str) -> np.ndarray:
        return y[:, target_names.index(name)]

    reports: dict[str, Any] = {}
    artifacts: dict[str, Any] = {}
    terminal = target(f"terminal_return_{horizon}s")
    terminal_truth = np.digitize(
        terminal, RETURN_BIN_EDGES[1:-1], right=False
    ).astype(np.int16)
    distribution_model = lgb.LGBMClassifier(**model_parameters("multiclass"))
    distribution_model.fit(
        x[train], terminal_truth[train], sample_weight=train_weights,
        eval_set=[(x[validation], terminal_truth[validation])],
        callbacks=[lgb.early_stopping(30, verbose=False)],
    )
    validation_probability = complete_probabilities(distribution_model, x[validation])
    raw_test_probability = complete_probabilities(distribution_model, x[test])
    test_probability, temperature = temperature_calibrate(
        validation_probability, terminal_truth[validation], raw_test_probability
    )
    name = f"terminal_distribution_{horizon}s"
    reports[name] = {
        "kind": "lightgbm_multiclass_terminal_return_distribution",
        "bins": list(RETURN_BIN_LABELS),
        "best_iteration": int(distribution_model.best_iteration_),
        "temperature": temperature,
        "constant_test": constant_multiclass_metrics(
            terminal_truth[train], train_weights, terminal_truth[test]
        ),
        "validation_raw": multiclass_metrics(
            terminal_truth[validation], validation_probability
        ),
        "test_raw": multiclass_metrics(terminal_truth[test], raw_test_probability),
        "test": multiclass_metrics(terminal_truth[test], test_probability),
        "test_campaign_balanced": multiclass_metrics(
            terminal_truth[test], test_probability, weights=test_weights
        ),
        "top_gain_features": importance(distribution_model, selected_names),
    }
    artifacts[name] = {"model": distribution_model, "temperature": temperature}

    event_probabilities: dict[str, np.ndarray] = {}
    for event_name, target_name in (
        ("mfe_at_least_50pct", f"mfe_p50_{horizon}s"),
        ("mae_at_most_minus20pct", f"mae_m20_{horizon}s"),
    ):
        truth = target(target_name).astype(np.int8)
        model = lgb.LGBMClassifier(**model_parameters("binary"))
        model.fit(
            x[train], truth[train], sample_weight=train_weights,
            eval_set=[(x[validation], truth[validation])],
            callbacks=[lgb.early_stopping(30, verbose=False)],
        )
        validation_probability = model.predict_proba(x[validation])[:, 1]
        raw_test_probability = model.predict_proba(x[test])[:, 1]
        test_probability, calibrator = platt_calibrate(
            validation_probability, truth[validation], raw_test_probability
        )
        full_name = f"{event_name}_{horizon}s"
        reports[full_name] = {
            "kind": "lightgbm_binary_with_validation_platt_calibration",
            "best_iteration": int(model.best_iteration_),
            "constant_test": constant_binary_metrics(
                truth[train], train_weights, truth[test]
            ),
            "validation_raw": binary_metrics(truth[validation], validation_probability),
            "test_raw": binary_metrics(truth[test], raw_test_probability),
            "test": binary_metrics(truth[test], test_probability),
            "test_campaign_balanced": binary_metrics(
                truth[test], test_probability, weights=test_weights
            ),
            "top_gain_features": importance(model, selected_names),
        }
        artifacts[full_name] = {"model": model, "calibrator": calibrator}
        event_probabilities[event_name] = test_probability

    reports[f"decision_proxy_{horizon}s"] = decision_proxy_metrics(
        terminal[test],
        target(f"mfe_{horizon}s")[test],
        target(f"mae_{horizon}s")[test],
        event_probabilities["mfe_at_least_50pct"],
        event_probabilities["mae_at_most_minus20pct"],
        test_weights,
    )
    return reports, artifacts


def main() -> int:
    args = parse_args()
    if args.output_dir.exists() and any(args.output_dir.iterdir()) and not args.replace:
        raise RuntimeError(f"output directory is nonempty: {args.output_dir}; use --replace")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if args.replace:
        for pattern in ("*.joblib", "report.json"):
            for artifact in args.output_dir.glob(pattern):
                artifact.unlink()
    manifest = json.loads(args.dataset.with_suffix(".manifest.json").read_text())
    with np.load(args.dataset) as values:
        x = values["features"].astype(np.float32)
        y = values["targets"].astype(np.float32)
        epochs = values["observation_epoch"]
        starts = values["campaign_start_epoch"]
        mint_codes = values["mint_code"]
    feature_names = list(manifest["feature_names"])
    target_names = list(manifest["target_names"])
    groups, spans = campaign_groups(mint_codes, starts, epochs)
    masks, boundaries = chronological_masks(groups, spans)
    train, validation, test = masks["train"], masks["validation"], masks["test"]
    train_weights = balanced_weights(groups, train)
    test_weights = balanced_weights(groups, test)

    finite_train = np.isfinite(x[train])
    available = finite_train.any(axis=0)
    variable = np.nanvar(x[train][:, available], axis=0) > 1e-14
    kept_indices = np.flatnonzero(available)[variable]
    kept_set = set(kept_indices.tolist())
    selected_names = [feature_names[index] for index in kept_indices]
    excluded = [name for index, name in enumerate(feature_names) if index not in kept_set]
    x = x[:, kept_indices]

    report: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset.resolve()),
        "dataset_version": manifest["dataset_version"],
        "status": "single_day_fixed_challenger_not_evidence_of_edge",
        "production_eligible": False,
        "model_family": "LightGBM gradient-boosted decision trees",
        "configuration": model_parameters("binary"),
        "feature_count_declared": len(feature_names),
        "feature_count_used": len(selected_names),
        "features_used": selected_names,
        "features_excluded_all_missing_or_constant_in_training": excluded,
        "split": boundaries,
        "rows": {name: int(mask.sum()) for name, mask in masks.items()},
        "targets": {},
        "warning": (
            "One day can compare plumbing and preliminary ranking only. Model-family "
            "selection requires multi-day walk-forward evaluation and an untouched holdout."
        ),
    }

    with parallel_backend("loky", inner_max_num_threads=2):
        fitted = Parallel(n_jobs=4, max_nbytes="32M")(
            delayed(fit_horizon)(
                horizon, x, y, target_names, selected_names,
                train, validation, test, train_weights, test_weights,
            )
            for horizon in HORIZONS
        )
    for reports, artifacts in fitted:
        report["targets"].update(reports)
        for name, artifact in artifacts.items():
            joblib.dump(artifact, args.output_dir / f"{name}.joblib", compress=3)
    report_path = args.output_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "status": "complete", "report": str(report_path),
        "models": len([key for key in report["targets"] if not key.startswith("decision_proxy_")]),
        "features_used": len(selected_names), "split": boundaries,
        "rows": report["rows"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
