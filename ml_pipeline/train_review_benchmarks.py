#!/usr/bin/env python3
"""Train memory-conscious logistic and fixed LightGBM review benchmarks.

This is a single chronological development split, not walk-forward evaluation.
The untouched holdout is never opened by this program.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
from scipy.optimize import minimize_scalar
from sklearn.linear_model import LogisticRegression, SGDClassifier
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    log_loss,
    roc_auc_score,
)

from review_training_policy import POLICY_VERSION
from train_trajectory_logistic_v2 import RETURN_BIN_EDGES, RETURN_BIN_LABELS


CHUNK_ROWS = 100_000
RANDOM_SEED = 8272026
STANDARDIZED_FEATURE_CLIP = 20.0
LINEAR_LEARNING_RATE = 1e-3
TERMINAL_MIDPOINTS = np.asarray((-0.40, -0.25, -0.15, -0.05, 0.05, 0.15, 0.35, 0.75, 1.25))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir", type=Path,
        default=Path("data/ml_model/review/pre_walk_forward_v1/dataset"),
    )
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path("data/ml_model/review/pre_walk_forward_v1/benchmarks"),
    )
    parser.add_argument("--linear-passes", type=int, default=3)
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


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


def load_arrays(root: Path, partition: str) -> dict[str, np.ndarray]:
    fields = (
        "features", "targets", "observation_epoch", "campaign_start_epoch",
        "campaign_ordinal", "mint_code", "date_code",
    )
    return {
        field: np.load(root / f"{partition}_{field}.npy", mmap_mode="r")
        for field in fields
    }


def target_truth(values: np.ndarray, name: str) -> np.ndarray:
    if name.startswith("terminal_return_"):
        return np.digitize(values, RETURN_BIN_EDGES[1:-1], right=False).astype(np.int16)
    return values.astype(np.int8, copy=False)


def group_keys(arrays: dict[str, np.ndarray], start: int, end: int) -> np.ndarray:
    mint = np.asarray(arrays["mint_code"][start:end], dtype=np.uint64)
    campaign = np.asarray(arrays["campaign_start_epoch"][start:end], dtype=np.uint64)
    if campaign.max(initial=0) >= 2**32:
        raise RuntimeError("campaign epoch cannot be packed into 32 bits")
    return (mint << np.uint64(32)) | campaign


def campaign_weights(arrays: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, float]:
    chunks = [group_keys(arrays, start, min(start + CHUNK_ROWS, len(arrays["features"])))
              for start in range(0, len(arrays["features"]), CHUNK_ROWS)]
    keys = np.concatenate(chunks)
    unique, counts = np.unique(keys, return_counts=True)
    normalizer = len(keys) / len(unique)
    return unique, counts, float(normalizer)


def weights_for(keys: np.ndarray, unique: np.ndarray, counts: np.ndarray, normalizer: float) -> np.ndarray:
    positions = np.searchsorted(unique, keys)
    if np.any(positions == len(unique)) or not np.array_equal(unique[positions], keys):
        raise RuntimeError("campaign weight lookup failed")
    return (normalizer / counts[positions]).astype(np.float64)


def fit_scaler(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    count = np.zeros(x.shape[1], dtype=np.int64)
    total = np.zeros(x.shape[1], dtype=np.float64)
    total_square = np.zeros(x.shape[1], dtype=np.float64)
    for start in range(0, len(x), CHUNK_ROWS):
        values = np.asarray(x[start:start + CHUNK_ROWS], dtype=np.float64)
        finite = np.isfinite(values)
        count += finite.sum(axis=0)
        safe = np.where(finite, values, 0.0)
        total += safe.sum(axis=0)
        total_square += np.square(safe).sum(axis=0)
    if np.any(count == 0):
        raise RuntimeError("linear baseline received an all-missing feature")
    mean = total / count
    variance = np.maximum(total_square / count - np.square(mean), 1e-12)
    return mean.astype(np.float32), np.sqrt(variance).astype(np.float32)


def transform(values: np.ndarray, mean: np.ndarray, scale: np.ndarray) -> np.ndarray:
    result = np.asarray(values, dtype=np.float32).copy()
    missing = ~np.isfinite(result)
    if missing.any():
        rows, columns = np.nonzero(missing)
        result[rows, columns] = mean[columns]
    result -= mean
    result /= scale
    # A handful of valid microcap jumps can be hundreds of standard deviations
    # from the mean.  Leaving them unbounded makes a campaign-weighted SGD step
    # overflow, while clipping only the optimizer input preserves the raw data
    # and keeps the transparent baseline numerically well-defined.
    np.clip(result, -STANDARDIZED_FEATURE_CLIP, STANDARDIZED_FEATURE_CLIP, out=result)
    if not np.isfinite(result).all():
        raise RuntimeError("linear baseline transform produced a non-finite value")
    return result


def binary_calibrator(validation_probability: np.ndarray, truth: np.ndarray) -> LogisticRegression | None:
    if len(np.unique(truth)) < 2:
        return None
    logits = np.log(np.clip(validation_probability, 1e-7, 1 - 1e-7) / np.clip(1-validation_probability, 1e-7, 1))
    model = LogisticRegression(C=1e6, solver="lbfgs", max_iter=300)
    model.fit(logits.reshape(-1, 1), truth)
    return model


def apply_binary_calibrator(model: LogisticRegression | None, probability: np.ndarray) -> np.ndarray:
    if model is None:
        return probability
    logits = np.log(np.clip(probability, 1e-7, 1 - 1e-7) / np.clip(1-probability, 1e-7, 1))
    return model.predict_proba(logits.reshape(-1, 1))[:, 1]


def multiclass_temperature(probability: np.ndarray, truth: np.ndarray) -> float:
    validate_probability(probability, terminal=True, context="temperature calibration")
    logits = np.log(np.clip(probability, 1e-12, 1.0))
    def objective(temperature: float) -> float:
        scaled = logits / temperature
        scaled -= scaled.max(axis=1, keepdims=True)
        values = np.exp(scaled)
        values /= values.sum(axis=1, keepdims=True)
        return float(-np.log(np.clip(values[np.arange(len(truth)), truth], 1e-12, 1)).mean())
    fitted = minimize_scalar(objective, bounds=(0.25, 5.0), method="bounded")
    if not fitted.success:
        raise RuntimeError("temperature calibration failed")
    return float(fitted.x)


def apply_temperature(probability: np.ndarray, temperature: float) -> np.ndarray:
    logits = np.log(np.clip(probability, 1e-12, 1.0)) / temperature
    logits -= logits.max(axis=1, keepdims=True)
    values = np.exp(logits)
    return values / values.sum(axis=1, keepdims=True)


def metrics(truth: np.ndarray, probability: np.ndarray, terminal: bool) -> dict[str, float]:
    if terminal:
        predicted = probability.argmax(axis=1)
        return {
            "log_loss": float(log_loss(truth, probability, labels=list(range(len(RETURN_BIN_LABELS))))),
            "accuracy": float(accuracy_score(truth, predicted)),
            "expected_return_mean": float((probability @ TERMINAL_MIDPOINTS).mean()),
        }
    result = {
        "prevalence": float(truth.mean()),
        "log_loss": float(log_loss(truth, probability, labels=[0, 1])),
        "brier": float(brier_score_loss(truth, probability)),
    }
    if len(np.unique(truth)) == 2:
        result["roc_auc"] = float(roc_auc_score(truth, probability))
        result["average_precision"] = float(average_precision_score(truth, probability))
    return result


def constant_metrics(train_truth: np.ndarray, test_truth: np.ndarray, terminal: bool) -> dict[str, float]:
    if terminal:
        counts = np.bincount(train_truth, minlength=len(RETURN_BIN_LABELS)).astype(np.float64)
        probability = counts / counts.sum()
        tiled = np.broadcast_to(probability, (len(test_truth), len(probability)))
        return metrics(test_truth, tiled, True)
    probability = np.full(len(test_truth), float(train_truth.mean()), dtype=np.float64)
    return metrics(test_truth, probability, False)


def predict(model: Any, x: np.ndarray, mean: np.ndarray | None, scale: np.ndarray | None, terminal: bool) -> np.ndarray:
    if hasattr(model, "coef_") and not np.isfinite(model.coef_).all():
        raise RuntimeError("model contains a non-finite coefficient")
    outputs = []
    for start in range(0, len(x), CHUNK_ROWS):
        values = np.asarray(x[start:start + CHUNK_ROWS])
        if mean is not None and scale is not None:
            values = transform(values, mean, scale)
        probability = model.predict_proba(values)
        if terminal and probability.shape[1] != len(RETURN_BIN_LABELS):
            complete = np.full(
                (len(probability), len(RETURN_BIN_LABELS)), 1e-12, dtype=np.float64
            )
            for source_column, class_value in enumerate(model.classes_):
                complete[:, int(class_value)] = probability[:, source_column]
            complete /= complete.sum(axis=1, keepdims=True)
            probability = complete
        elif not terminal:
            probability = probability[:, 1]
        validate_probability(probability, terminal, context="model prediction")
        outputs.append(probability)
    return np.concatenate(outputs)


def validate_probability(probability: np.ndarray, terminal: bool, context: str) -> None:
    if not np.isfinite(probability).all():
        raise RuntimeError(f"{context} produced a non-finite probability")
    if terminal:
        row_sum = probability.sum(axis=1)
        if np.any(row_sum <= 0) or not np.allclose(row_sum, 1.0, rtol=1e-5, atol=1e-7):
            raise RuntimeError(f"{context} produced invalid multiclass probability rows")
    elif np.any((probability < 0) | (probability > 1)):
        raise RuntimeError(f"{context} produced a probability outside [0, 1]")


def make_linear_model() -> SGDClassifier:
    return SGDClassifier(
        loss="log_loss", penalty="l2", alpha=1e-5, average=True,
        random_state=RANDOM_SEED, learning_rate="constant",
        eta0=LINEAR_LEARNING_RATE, fit_intercept=True,
    )


def diagnostic_metrics(
    truth: np.ndarray, probability: np.ndarray, ordinals: np.ndarray, terminal: bool
) -> dict[str, dict[str, float]]:
    return {
        "initial_launch": metrics(truth[ordinals == 0], probability[ordinals == 0], terminal),
        "resurgence": metrics(truth[ordinals > 0], probability[ordinals > 0], terminal),
    }


def fit_logistic(
    dataset: Path, output: Path, features: list[str], targets: list[str], passes: int
) -> dict[str, Any]:
    train = load_arrays(dataset, "train")
    validation = load_arrays(dataset, "validation")
    test = load_arrays(dataset, "test")
    mean, scale = fit_scaler(train["features"])
    unique, counts, normalizer = campaign_weights(train)
    models: dict[str, SGDClassifier] = {}
    for name in targets:
        models[name] = make_linear_model()
    for pass_index in range(passes):
        for start in range(0, len(train["features"]), CHUNK_ROWS):
            end = min(start + CHUNK_ROWS, len(train["features"]))
            x = transform(train["features"][start:end], mean, scale)
            sample_weight = weights_for(group_keys(train, start, end), unique, counts, normalizer)
            for column, name in enumerate(targets):
                terminal = name.startswith("terminal_return_")
                truth = target_truth(np.asarray(train["targets"][start:end, column]), name)
                models[name].partial_fit(
                    x, truth, classes=np.arange(9) if terminal else np.asarray([0, 1]),
                    sample_weight=sample_weight,
                )
                if not np.isfinite(models[name].coef_).all() or not np.isfinite(models[name].intercept_).all():
                    raise RuntimeError(f"linear baseline diverged while fitting {name}")
        print(json.dumps({"model": "logistic", "pass": pass_index + 1, "passes": passes}), flush=True)
    output.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "model_family": "streaming L2 logistic regression (SGD optimizer)",
        "policy_version": POLICY_VERSION,
        "features": features,
        "targets": {},
        "linear_passes": passes,
        "standardized_feature_clip": STANDARDIZED_FEATURE_CLIP,
        "linear_learning_rate": LINEAR_LEARNING_RATE,
        "warning": "Pre-walk-forward chronological benchmark only; not evidence of live edge.",
    }
    validation_ordinals = np.asarray(validation["campaign_ordinal"])
    test_ordinals = np.asarray(test["campaign_ordinal"])
    for column, name in enumerate(targets):
        terminal = name.startswith("terminal_return_")
        model = models[name]
        validation_truth = target_truth(np.asarray(validation["targets"][:, column]), name)
        test_truth = target_truth(np.asarray(test["targets"][:, column]), name)
        train_truth = target_truth(np.asarray(train["targets"][:, column]), name)
        validation_probability = predict(model, validation["features"], mean, scale, terminal)
        test_probability = predict(model, test["features"], mean, scale, terminal)
        calibration: Any
        if terminal:
            calibration = multiclass_temperature(validation_probability, validation_truth)
            validation_probability = apply_temperature(validation_probability, calibration)
            test_probability = apply_temperature(test_probability, calibration)
        else:
            calibration = binary_calibrator(validation_probability, validation_truth)
            validation_probability = apply_binary_calibrator(calibration, validation_probability)
            test_probability = apply_binary_calibrator(calibration, test_probability)
        report["targets"][name] = {
            "constant_test": constant_metrics(train_truth, test_truth, terminal),
            "validation": metrics(validation_truth, validation_probability, terminal),
            "test": metrics(test_truth, test_probability, terminal),
            "test_by_campaign_type": diagnostic_metrics(test_truth, test_probability, test_ordinals, terminal),
        }
        joblib.dump({"model": model, "calibration": calibration}, output / f"{name}.joblib", compress=3)
    joblib.dump({
        "mean": mean,
        "scale": scale,
        "features": features,
        "standardized_feature_clip": STANDARDIZED_FEATURE_CLIP,
        "linear_learning_rate": LINEAR_LEARNING_RATE,
    }, output / "preprocessor.joblib", compress=3)
    atomic_json(output / "report.json", report)
    return report


def lightgbm_parameters(terminal: bool) -> dict[str, Any]:
    return {
        "objective": "multiclass" if terminal else "binary",
        "num_class": 9 if terminal else None,
        "n_estimators": 300,
        "learning_rate": 0.04,
        "num_leaves": 15,
        "max_depth": 5,
        "min_child_samples": 200,
        "subsample": 0.8,
        "subsample_freq": 1,
        "colsample_bytree": 0.8,
        "reg_alpha": 1.0,
        "reg_lambda": 5.0,
        "random_state": RANDOM_SEED,
        "deterministic": True,
        "force_col_wise": True,
        "verbosity": -1,
        "n_jobs": 4,
    }


def fit_lightgbm(dataset: Path, output: Path, features: list[str], targets: list[str]) -> dict[str, Any]:
    train = load_arrays(dataset, "train")
    validation = load_arrays(dataset, "validation")
    test = load_arrays(dataset, "test")
    unique, counts, normalizer = campaign_weights(train)
    train_keys = group_keys(train, 0, len(train["features"]))
    sample_weight = weights_for(train_keys, unique, counts, normalizer)
    del train_keys
    output.mkdir(parents=True, exist_ok=True)
    partial_path = output / "report.partial.json"
    report: dict[str, Any] = json.loads(partial_path.read_text()) if partial_path.exists() else {
        "model_family": "fixed LightGBM gradient-boosted trees",
        "policy_version": POLICY_VERSION,
        "features": features,
        "targets": {},
        "configuration": lightgbm_parameters(False),
        "warning": "Pre-walk-forward chronological benchmark only; not evidence of live edge.",
    }
    test_ordinals = np.asarray(test["campaign_ordinal"])
    for column, name in enumerate(targets):
        artifact_path = output / f"{name}.joblib"
        if name in report["targets"] and artifact_path.is_file():
            print(json.dumps({"model": "lightgbm", "target": name, "status": "already_complete"}), flush=True)
            continue
        terminal = name.startswith("terminal_return_")
        train_truth = target_truth(np.asarray(train["targets"][:, column]), name)
        validation_truth = target_truth(np.asarray(validation["targets"][:, column]), name)
        test_truth = target_truth(np.asarray(test["targets"][:, column]), name)
        parameters = {key: value for key, value in lightgbm_parameters(terminal).items() if value is not None}
        model = lgb.LGBMClassifier(**parameters)
        model.fit(train["features"], train_truth, sample_weight=sample_weight, feature_name=features)
        validation_probability = predict(model, validation["features"], None, None, terminal)
        test_probability = predict(model, test["features"], None, None, terminal)
        calibration: Any
        if terminal:
            calibration = multiclass_temperature(validation_probability, validation_truth)
            validation_probability = apply_temperature(validation_probability, calibration)
            test_probability = apply_temperature(test_probability, calibration)
        else:
            calibration = binary_calibrator(validation_probability, validation_truth)
            validation_probability = apply_binary_calibrator(calibration, validation_probability)
            test_probability = apply_binary_calibrator(calibration, test_probability)
        report["targets"][name] = {
            "constant_test": constant_metrics(train_truth, test_truth, terminal),
            "validation": metrics(validation_truth, validation_probability, terminal),
            "test": metrics(test_truth, test_probability, terminal),
            "test_by_campaign_type": diagnostic_metrics(test_truth, test_probability, test_ordinals, terminal),
        }
        joblib.dump({"model": model, "calibration": calibration}, artifact_path, compress=3)
        atomic_json(partial_path, report)
        print(json.dumps({"model": "lightgbm", "target": name, "status": "complete"}), flush=True)
    atomic_json(output / "report.json", report)
    partial_path.unlink(missing_ok=True)
    return report


def comparison(logistic: dict[str, Any], lightgbm: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for name in logistic["targets"]:
        terminal = name.startswith("terminal_return_")
        metric_name = "log_loss" if terminal else "average_precision"
        linear_value = logistic["targets"][name]["test"][metric_name]
        tree_value = lightgbm["targets"][name]["test"][metric_name]
        rows.append({
            "target": name, "primary_metric": metric_name,
            "logistic": linear_value, "lightgbm": tree_value,
            "lightgbm_better": tree_value < linear_value if terminal else tree_value > linear_value,
        })
    return {
        "status": "review_required_before_walk_forward",
        "production_eligible": False,
        "targets": rows,
        "lightgbm_primary_metric_wins": sum(row["lightgbm_better"] for row in rows),
        "required_next_action": "Human review; do not start walk-forward automatically.",
    }


def write_summary(path: Path, result: dict[str, Any]) -> None:
    lines = [
        "# Pre-walk-forward benchmark review",
        "",
        "Status: stopped for human review. Walk-forward evaluation has not started.",
        "",
        "The constant score asks what happens if we ignore every feature. The logistic score",
        "asks whether simple smooth relationships help. LightGBM asks whether nonlinear",
        "feature combinations improve on that transparent baseline.",
        "",
        "| Target | Metric | Logistic | LightGBM | Winner |",
        "|---|---:|---:|---:|---|",
    ]
    for row in result["targets"]:
        winner = "LightGBM" if row["lightgbm_better"] else "Logistic"
        lines.append(
            f"| {row['target']} | {row['primary_metric']} | {row['logistic']:.6f} | "
            f"{row['lightgbm']:.6f} | {winner} |"
        )
    lines.extend((
        "",
        "These results are one chronological development split, not proof of edge.",
        "The newest five days remain untouched. Full walk-forward evaluation requires approval.",
        "",
    ))
    path.write_text("\n".join(lines))


def main() -> int:
    args = parse_args()
    complete = json.loads((args.dataset_dir / "complete.manifest.json").read_text())
    plan = json.loads((args.dataset_dir / "plan.json").read_text())
    if complete.get("plan_sha256") != plan.get("plan_sha256"):
        raise RuntimeError("review dataset completion does not match its plan")
    if args.output_dir.exists() and any(args.output_dir.iterdir()) and not args.replace:
        raise RuntimeError("benchmark output exists; pass --replace deliberately")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    features = list(plan["features"])
    targets = list(plan["targets"])
    logistic_report = args.output_dir / "logistic" / "report.json"
    logistic = (
        json.loads(logistic_report.read_text()) if logistic_report.is_file()
        else fit_logistic(args.dataset_dir, args.output_dir / "logistic", features, targets, args.linear_passes)
    )
    lightgbm = fit_lightgbm(args.dataset_dir, args.output_dir / "lightgbm", features, targets)
    result = comparison(logistic, lightgbm)
    result["created_at_utc"] = datetime.now(timezone.utc).isoformat()
    result["plan_sha256"] = plan["plan_sha256"]
    atomic_json(args.output_dir / "comparison.json", result)
    write_summary(args.output_dir / "SUMMARY.md", result)
    atomic_json(args.output_dir / "STOP_BEFORE_WALK_FORWARD.json", {
        "status": "awaiting_user_review",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "walk_forward_started": False,
        "comparison": str((args.output_dir / "comparison.json").resolve()),
    })
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
