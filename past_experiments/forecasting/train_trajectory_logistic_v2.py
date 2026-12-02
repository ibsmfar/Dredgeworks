#!/usr/bin/env python3
"""Train the mandatory transparent trajectory-v2 logistic baseline only.

This is intentionally not LightGBM and not a trading strategy.  The one-day
pilot proves feature/target/split plumbing and establishes a linear benchmark
that later models must beat on unseen chronological data.
"""

from __future__ import annotations

import argparse
import json
import math
import warnings
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from joblib import Parallel, delayed, parallel_backend
from sklearn.impute import SimpleImputer
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    log_loss,
    roc_auc_score,
)
from sklearn.preprocessing import StandardScaler


MODEL_VERSION = "trajectory_logistic_v3_aug24_usd_baseline"
DEFAULT_DATASET = Path("data/ml_model/trajectory_v3_aug24_usd.npz")
DEFAULT_OUTPUT = Path("data/ml_model/models/trajectory_logistic_v3_aug24_usd_baseline")
RETURN_BIN_EDGES = (-math.inf, -0.30, -0.20, -0.10, 0.0, 0.10, 0.20, 0.50, 1.00, math.inf)
RETURN_BIN_LABELS = (
    "below_-30%", "-30%_to_-20%", "-20%_to_-10%", "-10%_to_0%",
    "0%_to_+10%", "+10%_to_+20%", "+20%_to_+50%",
    "+50%_to_+100%", "above_+100%",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def campaign_groups(
    mint_code: np.ndarray,
    campaign_start: np.ndarray,
    observation_epoch: np.ndarray,
) -> tuple[np.ndarray, dict[int, dict[str, int]]]:
    pairs = np.column_stack((mint_code.astype(np.int64), campaign_start))
    _, inverse = np.unique(pairs, axis=0, return_inverse=True)
    spans: dict[int, dict[str, int]] = {}
    for index, group in enumerate(inverse):
        epoch = int(observation_epoch[index])
        item = spans.setdefault(int(group), {
            "first": epoch, "last": epoch, "label_end": epoch + 300,
        })
        item["first"] = min(item["first"], epoch)
        item["last"] = max(item["last"], epoch)
        item["label_end"] = max(item["label_end"], epoch + 300)
    return inverse.astype(np.int32), spans


def chronological_masks(
    groups: np.ndarray, spans: dict[int, dict[str, int]]
) -> tuple[dict[str, np.ndarray], dict[str, int]]:
    ordered = sorted(spans, key=lambda group: (spans[group]["first"], group))
    if len(ordered) < 20:
        raise RuntimeError("too few campaigns for the one-day chronological smoke split")
    train_seed = ordered[min(len(ordered) - 1, int(len(ordered) * 0.60))]
    validation_seed = ordered[min(len(ordered) - 1, int(len(ordered) * 0.80))]
    train_end = spans[train_seed]["first"]
    validation_end = spans[validation_seed]["first"]
    assignment: dict[int, str] = {}
    for group, span in spans.items():
        if span["label_end"] < train_end:
            assignment[group] = "train"
        elif span["first"] >= train_end and span["label_end"] < validation_end:
            assignment[group] = "validation"
        elif span["first"] >= validation_end:
            assignment[group] = "test"
        else:
            assignment[group] = "purged"
    masks = {
        name: np.asarray([assignment[int(group)] == name for group in groups], dtype=bool)
        for name in ("train", "validation", "test", "purged")
    }
    if any(not masks[name].any() for name in ("train", "validation", "test")):
        raise RuntimeError("chronological split produced an empty research partition")
    return masks, {
        "train_end_epoch": train_end,
        "validation_end_epoch": validation_end,
        "campaigns_train": sum(value == "train" for value in assignment.values()),
        "campaigns_validation": sum(value == "validation" for value in assignment.values()),
        "campaigns_test": sum(value == "test" for value in assignment.values()),
        "campaigns_purged": sum(value == "purged" for value in assignment.values()),
    }


def balanced_weights(groups: np.ndarray, mask: np.ndarray) -> np.ndarray:
    selected = groups[mask]
    counts = Counter(int(value) for value in selected)
    values = np.asarray([1.0 / counts[int(value)] for value in selected], dtype=np.float64)
    return values / values.mean()


def binary_metrics(
    truth: np.ndarray,
    probability: np.ndarray,
    *,
    weights: np.ndarray | None = None,
) -> dict[str, Any]:
    probability = np.clip(probability, 1e-7, 1 - 1e-7)
    result: dict[str, Any] = {
        "rows": int(len(truth)),
        "prevalence": float(np.average(truth, weights=weights)),
        "brier": float(brier_score_loss(truth, probability, sample_weight=weights)),
        "log_loss": float(log_loss(truth, probability, sample_weight=weights, labels=[0, 1])),
    }
    if len(np.unique(truth)) == 2:
        result["roc_auc"] = float(roc_auc_score(truth, probability, sample_weight=weights))
        result["average_precision"] = float(
            average_precision_score(truth, probability, sample_weight=weights)
        )
    cutoff = float(np.quantile(probability, 0.90))
    selected = probability >= cutoff
    result["top_decile_cutoff"] = cutoff
    result["top_decile_rows"] = int(selected.sum())
    result["top_decile_hit_rate"] = float(truth[selected].mean()) if selected.any() else None
    return result


def multiclass_metrics(
    truth: np.ndarray,
    probability: np.ndarray,
    *,
    weights: np.ndarray | None = None,
) -> dict[str, Any]:
    labels = np.arange(len(RETURN_BIN_LABELS))
    probability = np.clip(probability, 1e-9, 1.0)
    probability /= probability.sum(axis=1, keepdims=True)
    actual = {
        RETURN_BIN_LABELS[index]: float(np.average(truth == index, weights=weights))
        for index in labels
    }
    predicted = {
        RETURN_BIN_LABELS[index]: float(np.average(probability[:, index], weights=weights))
        for index in labels
    }
    return {
        "rows": int(len(truth)),
        "log_loss": float(log_loss(
            truth, probability, labels=labels, sample_weight=weights
        )),
        "accuracy": float(accuracy_score(
            truth, probability.argmax(axis=1), sample_weight=weights
        )),
        "actual_distribution": actual,
        "mean_predicted_distribution": predicted,
    }


def constant_binary_metrics(
    train_truth: np.ndarray,
    train_weights: np.ndarray,
    test_truth: np.ndarray,
) -> dict[str, Any]:
    prevalence = float(np.average(train_truth, weights=train_weights))
    return binary_metrics(test_truth, np.full(len(test_truth), prevalence))


def constant_multiclass_metrics(
    train_truth: np.ndarray,
    train_weights: np.ndarray,
    test_truth: np.ndarray,
) -> dict[str, Any]:
    probability = np.asarray([
        np.average(train_truth == index, weights=train_weights)
        for index in range(len(RETURN_BIN_LABELS))
    ])
    probability = np.maximum(probability, 1e-9)
    probability /= probability.sum()
    return multiclass_metrics(
        test_truth, np.repeat(probability[None, :], len(test_truth), axis=0)
    )


def decision_proxy_metrics(
    terminal_return: np.ndarray,
    mfe: np.ndarray,
    mae: np.ndarray,
    upside_probability: np.ndarray,
    downside_probability: np.ndarray,
    weights: np.ndarray,
) -> dict[str, Any]:
    """Evaluate ranking quality without pretending it is executable PnL."""

    score = upside_probability - downside_probability
    cutoff = float(np.quantile(score, 0.90))
    selected = score >= cutoff

    def summarize(mask: np.ndarray, sample_weights: np.ndarray | None) -> dict[str, Any]:
        if not mask.any():
            return {"rows": 0}
        chosen_weights = sample_weights[mask] if sample_weights is not None else None
        return {
            "rows": int(mask.sum()),
            "terminal_return_mean": float(np.average(terminal_return[mask], weights=chosen_weights)),
            "terminal_return_median": float(np.median(terminal_return[mask])),
            "mfe_mean": float(np.average(mfe[mask], weights=chosen_weights)),
            "mfe_median": float(np.median(mfe[mask])),
            "mae_mean": float(np.average(mae[mask], weights=chosen_weights)),
            "mae_median": float(np.median(mae[mask])),
            "mfe_at_least_50pct_rate": float(np.average(mfe[mask] >= 0.50, weights=chosen_weights)),
            "mae_at_most_minus20pct_rate": float(np.average(mae[mask] <= -0.20, weights=chosen_weights)),
        }

    return {
        "definition": "top decile of P(MFE>=50%) minus P(MAE<=-20%)",
        "warning": "retrospective ranking diagnostic only; not executable PnL",
        "score_cutoff": cutoff,
        "all_test_rows": summarize(np.ones(len(score), dtype=bool), None),
        "selected_test_rows": summarize(selected, None),
        "selected_test_rows_campaign_balanced": summarize(selected, weights),
    }


def complete_probabilities(model: LogisticRegression, matrix: np.ndarray, classes: int) -> np.ndarray:
    partial = model.predict_proba(matrix)
    output = np.full((len(matrix), classes), 1e-9, dtype=np.float64)
    for index, class_value in enumerate(model.classes_):
        output[:, int(class_value)] = partial[:, index]
    output /= output.sum(axis=1, keepdims=True)
    return output


def coefficient_summary(model: LogisticRegression, feature_names: list[str]) -> dict[str, Any]:
    coefficients = model.coef_
    result: dict[str, Any] = {}
    for index, class_value in enumerate(model.classes_):
        values = coefficients[index if len(coefficients) > 1 else 0]
        order = np.argsort(np.abs(values))[::-1][:15]
        result[str(class_value)] = [
            {"feature": feature_names[item], "coefficient": float(values[item])}
            for item in order
        ]
    return result


def fit_model(
    x: np.ndarray,
    truth: np.ndarray,
    train: np.ndarray,
    weights: np.ndarray,
) -> LogisticRegression:
    max_iter = 100
    model = LogisticRegression(
        solver="newton-cholesky", max_iter=max_iter, C=0.02, tol=1e-4,
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model.fit(x[train], truth[train], sample_weight=weights)
    convergence = [item for item in caught if isinstance(item.message, ConvergenceWarning)]
    linear_algebra = [
        item for item in caught
        if item.message.__class__.__name__ in {"LinAlgWarning", "LinAlgError"}
    ]
    if convergence or linear_algebra:
        messages = [str(item.message).splitlines()[0] for item in (*linear_algebra, *convergence)]
        raise RuntimeError(f"logistic solver warning: {messages}")
    if np.any(model.n_iter_ >= max_iter):
        raise RuntimeError(f"logistic fit did not converge: n_iter={model.n_iter_.tolist()}")
    return model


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
) -> tuple[dict[str, Any], dict[str, LogisticRegression]]:
    def target(name: str) -> np.ndarray:
        return y[:, target_names.index(name)]

    reports: dict[str, Any] = {}
    models: dict[str, LogisticRegression] = {}
    event_probabilities: dict[str, np.ndarray] = {}
    terminal = target(f"terminal_return_{horizon}s")
    truth = np.digitize(terminal, RETURN_BIN_EDGES[1:-1], right=False).astype(np.int16)
    model_name = f"terminal_distribution_{horizon}s"
    model = fit_model(x, truth, train, train_weights)
    validation_probability = complete_probabilities(
        model, x[validation], len(RETURN_BIN_LABELS)
    )
    test_probability = complete_probabilities(model, x[test], len(RETURN_BIN_LABELS))
    reports[model_name] = {
        "kind": "multinomial_terminal_return_distribution",
        "bins": list(RETURN_BIN_LABELS),
        "iterations": model.n_iter_.tolist(),
        "constant_test": constant_multiclass_metrics(
            truth[train], train_weights, truth[test]
        ),
        "validation": multiclass_metrics(truth[validation], validation_probability),
        "test": multiclass_metrics(truth[test], test_probability),
        "test_campaign_balanced": multiclass_metrics(
            truth[test], test_probability, weights=test_weights
        ),
        "top_coefficients": coefficient_summary(model, selected_names),
    }
    models[model_name] = model

    for event_name, target_name in (
        ("mfe_at_least_50pct", f"mfe_p50_{horizon}s"),
        ("mae_at_most_minus20pct", f"mae_m20_{horizon}s"),
    ):
        binary_truth = target(target_name).astype(np.int8)
        full_name = f"{event_name}_{horizon}s"
        binary_model = fit_model(x, binary_truth, train, train_weights)
        validation_probability = binary_model.predict_proba(x[validation])[:, 1]
        test_probability = binary_model.predict_proba(x[test])[:, 1]
        reports[full_name] = {
            "kind": "binary_logistic",
            "iterations": binary_model.n_iter_.tolist(),
            "constant_test": constant_binary_metrics(
                binary_truth[train], train_weights, binary_truth[test]
            ),
            "validation": binary_metrics(binary_truth[validation], validation_probability),
            "test": binary_metrics(binary_truth[test], test_probability),
            "test_campaign_balanced": binary_metrics(
                binary_truth[test], test_probability, weights=test_weights
            ),
            "top_coefficients": coefficient_summary(binary_model, selected_names),
        }
        models[full_name] = binary_model
        event_probabilities[event_name] = test_probability
    reports[f"decision_proxy_{horizon}s"] = decision_proxy_metrics(
        terminal[test],
        target(f"mfe_{horizon}s")[test],
        target(f"mae_{horizon}s")[test],
        event_probabilities["mfe_at_least_50pct"],
        event_probabilities["mae_at_most_minus20pct"],
        test_weights,
    )
    return reports, models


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
        x = values["features"].astype(np.float64)
        y = values["targets"].astype(np.float64)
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
    keep = finite_train.any(axis=0)
    finite_variance = np.nanvar(x[train][:, keep], axis=0) > 1e-14
    kept_indices = np.flatnonzero(keep)[finite_variance]
    excluded = [name for index, name in enumerate(feature_names) if index not in set(kept_indices)]
    selected_names = [feature_names[index] for index in kept_indices]
    x = x[:, kept_indices]
    imputer = SimpleImputer(strategy="median")
    imputer.fit(x[train])
    x = imputer.transform(x)
    scaler = StandardScaler()
    scaler.fit(x[train], sample_weight=train_weights)
    x = scaler.transform(x).astype(np.float32, copy=False)
    joblib.dump(
        {
            "declared_feature_names": feature_names,
            "selected_feature_indices": kept_indices,
            "selected_feature_names": selected_names,
            "imputer": imputer,
            "scaler": scaler,
        },
        args.output_dir / "preprocessor.joblib",
        compress=3,
    )

    report: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset.resolve()),
        "dataset_version": manifest["dataset_version"],
        "status": "single_day_plumbing_baseline_not_evidence_of_edge",
        "production_eligible": False,
        "model_family": "L2-regularized logistic regression",
        "feature_count_declared": len(feature_names),
        "feature_count_used": len(selected_names),
        "features_used": selected_names,
        "features_excluded_all_missing_or_constant_in_training": excluded,
        "split": boundaries,
        "rows": {name: int(mask.sum()) for name, mask in masks.items()},
        "targets": {},
        "warning": (
            "One day cannot demonstrate edge, regime robustness, or calibration stability. "
            "This run is only the mandatory transparent sanity baseline."
        ),
    }

    with parallel_backend("loky", inner_max_num_threads=1):
        horizon_results = Parallel(n_jobs=4, max_nbytes="32M")(
            delayed(fit_horizon)(
                horizon, x, y, target_names, selected_names,
                train, validation, test, train_weights, test_weights,
            )
            for horizon in (30, 60, 120, 300)
        )
    for reports, models in horizon_results:
        report["targets"].update(reports)
        for name, model in models.items():
            joblib.dump(model, args.output_dir / f"{name}.joblib", compress=3)

    report_path = args.output_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "status": "complete", "report": str(report_path),
        "models": len([
            name for name in report["targets"] if not name.startswith("decision_proxy_")
        ]),
        "features_used": len(selected_names), "split": boundaries,
        "rows": report["rows"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
