#!/usr/bin/env python3
"""Train and honestly evaluate Entry Evaluation Model v2."""

from __future__ import annotations

import argparse
import csv
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from train_entry_evaluation_model import (
    CANONICAL_TARGETS,
    FORBIDDEN_FEATURES,
    SPLIT_NAMES,
    _model_parameters,
    gain_importance,
    inverse_signed_log1p,
    load_dataset,
    regression_metrics,
    resolve_target_indices,
    signed_log1p,
    upside_quantiles,
)


DEFAULT_DATASET = Path("data/entry_evaluation_model_v1/training_v2/dataset.npz")
DEFAULT_OUTPUT = Path("data/entry_evaluation_model_v1/model_v2")


def classification_metrics(y: np.ndarray, probability: np.ndarray) -> dict[str, Any]:
    from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score

    y = np.asarray(y, dtype=np.int8)
    probability = np.clip(np.asarray(probability, dtype=np.float64), 1e-6, 1 - 1e-6)
    return {
        "n": int(len(y)),
        "positive_rate": float(np.mean(y)),
        "roc_auc": float(roc_auc_score(y, probability)) if len(np.unique(y)) == 2 else None,
        "average_precision": float(average_precision_score(y, probability)),
        "brier": float(brier_score_loss(y, probability)),
        "log_loss": float(log_loss(y, probability, labels=[0, 1])),
    }


def top_score_report(
    score: np.ndarray,
    truths: dict[str, np.ndarray],
    activity: np.ndarray,
) -> list[dict[str, Any]]:
    order = np.argsort(score)[::-1]
    output = []
    for fraction in (0.50, 0.20, 0.10, 0.05, 0.02):
        count = max(1, int(np.ceil(len(order) * fraction)))
        selected = order[:count]
        mfe = truths["mfe_30m"][selected]
        mae = truths["mae_30m"][selected]
        terminal = truths["terminal_return_30m"][selected]
        finite = np.isfinite(mfe) & np.isfinite(mae) & np.isfinite(terminal)
        row: dict[str, Any] = {
            "top_fraction": fraction,
            "n": count,
            "activity_rate": float(np.mean(activity[selected])),
            "regression_truth_n": int(finite.sum()),
        }
        if finite.any():
            row.update({
                "mfe_mean": float(np.mean(mfe[finite])),
                "mfe_median": float(np.median(mfe[finite])),
                "mfe_ge_20pct_rate": float(np.mean(mfe[finite] >= 0.20)),
                "mfe_ge_50pct_rate": float(np.mean(mfe[finite] >= 0.50)),
                "mae_mean": float(np.mean(mae[finite])),
                "terminal_mean": float(np.mean(terminal[finite])),
                "terminal_positive_rate": float(np.mean(terminal[finite] > 0)),
            })
        output.append(row)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    if args.output.exists() and any(args.output.iterdir()) and not args.replace:
        raise RuntimeError(f"output is nonempty: {args.output}; use --replace")
    args.output.mkdir(parents=True, exist_ok=True)
    if args.replace:
        for path in args.output.iterdir():
            if path.is_file():
                path.unlink()

    dataset = load_dataset(args.dataset)
    target_indices = resolve_target_indices(dataset.target_names)
    try:
        activity_index = dataset.target_names.index("has_swaps_30m")
    except ValueError as exc:
        raise ValueError("dataset lacks has_swaps_30m") from exc
    train = dataset.split == "train"
    validation = dataset.split == "validation"
    test = dataset.split == "test"
    available = np.isfinite(dataset.x[train]).any(axis=0)
    permitted = np.asarray([name not in FORBIDDEN_FEATURES for name in dataset.feature_names])
    variable = np.zeros(dataset.x.shape[1], dtype=bool)
    candidates = available & permitted
    variable[candidates] = np.nanvar(dataset.x[train][:, candidates], axis=0) > 1e-14
    feature_indices = np.flatnonzero(variable)
    x = dataset.x[:, feature_indices].copy()
    x[np.isinf(x)] = np.nan
    feature_names = [dataset.feature_names[index] for index in feature_indices]
    mcap_feature = dataset.feature_names.index("candidate_log1p_mcap_usd")
    candidate_mcap = np.expm1(dataset.x[:, mcap_feature])
    current_live_scope = (
        np.isfinite(candidate_mcap)
        & (candidate_mcap >= 120_000.0)
        & (candidate_mcap <= 7_000_000.0)
    )

    import joblib
    import lightgbm as lgb

    regression_predictions: dict[str, np.ndarray] = {}
    regression_truths: dict[str, np.ndarray] = {}
    target_reports: dict[str, Any] = {}
    for name in CANONICAL_TARGETS:
        truth = dataset.y[:, target_indices[name]].astype(np.float64)
        fit_train = train & np.isfinite(truth)
        fit_validation = validation & np.isfinite(truth)
        score_test = test & np.isfinite(truth)
        if fit_train.sum() < 100 or fit_validation.sum() < 20 or score_test.sum() < 20:
            raise ValueError(f"insufficient finite rows for {name}")
        model = lgb.LGBMRegressor(**_model_parameters(False))
        model.fit(
            x[fit_train], signed_log1p(truth[fit_train]),
            sample_weight=dataset.sample_weight[fit_train],
            eval_set=[(x[fit_validation], signed_log1p(truth[fit_validation]))],
            eval_sample_weight=[dataset.sample_weight[fit_validation]],
            eval_metric="l1", callbacks=[lgb.early_stopping(40, verbose=False)],
        )
        prediction_all = inverse_signed_log1p(model.predict(x))
        regression_predictions[name] = prediction_all
        regression_truths[name] = truth
        baseline = float(np.nanmedian(truth[fit_train]))
        target_reports[name] = {
            "rows": {
                "train": int(fit_train.sum()), "validation": int(fit_validation.sum()),
                "test": int(score_test.sum()),
            },
            "validation": regression_metrics(truth[fit_validation], prediction_all[fit_validation]),
            "test": regression_metrics(truth[score_test], prediction_all[score_test]),
            "current_live_scope_test": regression_metrics(
                truth[score_test & current_live_scope],
                prediction_all[score_test & current_live_scope],
            ),
            "test_constant_train_median_baseline": regression_metrics(
                truth[score_test], np.full(int(score_test.sum()), baseline)
            ),
            "best_iteration": int(model.best_iteration_ or 500),
            "top_gain_features": gain_importance(model, feature_names),
        }
        joblib.dump(
            {"model": model, "feature_names": feature_names, "target": name,
             "target_transform": "signed_log1p", "prediction_inverse": "inverse_signed_log1p"},
            args.output / f"{name}.joblib", compress=3,
        )

    activity = dataset.y[:, activity_index].astype(np.int8)
    classifier = lgb.LGBMClassifier(
        objective="binary", n_estimators=500, learning_rate=0.035,
        num_leaves=15, max_depth=5, min_child_samples=40,
        subsample=0.85, subsample_freq=1, colsample_bytree=0.80,
        reg_alpha=0.5, reg_lambda=3.0, random_state=8302026,
        deterministic=True, force_col_wise=True, verbosity=-1, n_jobs=2,
    )
    classifier.fit(
        x[train], activity[train], sample_weight=dataset.sample_weight[train],
        eval_set=[(x[validation], activity[validation])], eval_metric="binary_logloss",
        callbacks=[lgb.early_stopping(40, verbose=False)],
    )
    activity_probability = classifier.predict_proba(x)[:, 1]
    joblib.dump(
        {"model": classifier, "feature_names": feature_names, "target": "has_swaps_30m"},
        args.output / "has_swaps_30m.joblib", compress=3,
    )
    activity_report = {
        "validation": classification_metrics(activity[validation], activity_probability[validation]),
        "test": classification_metrics(activity[test], activity_probability[test]),
        "current_live_scope_test": classification_metrics(
            activity[test & current_live_scope],
            activity_probability[test & current_live_scope],
        ),
        "best_iteration": int(classifier.best_iteration_ or 500),
        "top_gain_features": gain_importance(classifier, feature_names),
    }

    # A direct probability of touching +50% is less sensitive to the very long
    # upside tail than a point estimate of maximum return. It is an event
    # probability, not a hand-assigned runner category.
    mfe_truth = regression_truths["mfe_30m"]
    upside_available = np.isfinite(mfe_truth)
    touch_50pct = (mfe_truth >= 0.50).astype(np.int8)
    upside_train = train & upside_available
    upside_validation = validation & upside_available
    upside_test = test & upside_available
    upside_classifier = lgb.LGBMClassifier(
        objective="binary", n_estimators=500, learning_rate=0.035,
        num_leaves=15, max_depth=5, min_child_samples=40,
        subsample=0.85, subsample_freq=1, colsample_bytree=0.80,
        reg_alpha=0.5, reg_lambda=3.0, random_state=8302026,
        deterministic=True, force_col_wise=True, verbosity=-1, n_jobs=2,
    )
    upside_classifier.fit(
        x[upside_train], touch_50pct[upside_train],
        sample_weight=dataset.sample_weight[upside_train],
        eval_set=[(x[upside_validation], touch_50pct[upside_validation])],
        eval_metric="binary_logloss",
        callbacks=[lgb.early_stopping(40, verbose=False)],
    )
    touch_50_probability = upside_classifier.predict_proba(x)[:, 1]
    joblib.dump(
        {"model": upside_classifier, "feature_names": feature_names,
         "target": "touch_50pct_30m"},
        args.output / "touch_50pct_30m.joblib", compress=3,
    )
    upside_report = {
        "definition": "representative price reaches at least +50% within 30 minutes",
        "validation": classification_metrics(
            touch_50pct[upside_validation], touch_50_probability[upside_validation]
        ),
        "test": classification_metrics(
            touch_50pct[upside_test], touch_50_probability[upside_test]
        ),
        "current_live_scope_test": classification_metrics(
            touch_50pct[upside_test & current_live_scope],
            touch_50_probability[upside_test & current_live_scope],
        ),
        "best_iteration": int(upside_classifier.best_iteration_ or 500),
        "top_gain_features": gain_importance(upside_classifier, feature_names),
    }

    # The primary ranking score is the direct held-out-compatible upside
    # probability. Activity remains a separate output, not a hidden hard gate.
    entry_score = touch_50_probability
    test_indices = np.flatnonzero(test)
    test_truths = {name: values[test] for name, values in regression_truths.items()}
    report = {
        "status": "complete_research_only",
        "production_eligible": False,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "model_family": "LightGBM activity classifier plus continuous path regressors",
        "rows": {name: int(np.sum(dataset.split == name)) for name in SPLIT_NAMES},
        "features_declared": len(dataset.feature_names),
        "features_used": feature_names,
        "activity_model": activity_report,
        "touch_50pct_30m_model": upside_report,
        "continuous_targets": target_reports,
        "test_upside_deciles_low_to_high": upside_quantiles(
            regression_predictions["mfe_30m"][test], test_truths
        ),
        "test_entry_score_top_slices": top_score_report(
            entry_score[test], test_truths, activity[test]
        ),
        "current_live_scope_test": {
            "rows": int(np.sum(test & current_live_scope)),
            "regression_rows": int(np.sum(
                test & current_live_scope & np.isfinite(regression_truths["mfe_30m"])
            )),
            "entry_score_top_slices": top_score_report(
                entry_score[test & current_live_scope],
                {
                    name: values[test & current_live_scope]
                    for name, values in regression_truths.items()
                },
                activity[test & current_live_scope],
            ),
        },
        "runtime": {
            "python": platform.python_version(), "numpy": np.__version__,
            "lightgbm": lgb.__version__,
        },
        "warning": "Held-out ranking evidence is not realized PnL and is not production approval.",
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    with (args.output / "test_predictions.csv").open("w", newline="") as handle:
        fields = [
            "episode_id", "observation_epoch", "actual_has_swaps_30m",
            "predicted_has_swaps_30m", "actual_touch_50pct_30m",
            "predicted_touch_50pct_30m", "entry_score",
        ] + [f"actual_{name}" for name in CANONICAL_TARGETS] + [
            f"predicted_{name}" for name in CANONICAL_TARGETS
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for source_index in test_indices:
            row: dict[str, Any] = {
                "episode_id": int(dataset.episode_id[source_index]),
                "observation_epoch": int(dataset.observation_epoch[source_index]),
                "actual_has_swaps_30m": int(activity[source_index]),
                "predicted_has_swaps_30m": float(activity_probability[source_index]),
                "actual_touch_50pct_30m": int(touch_50pct[source_index]),
                "predicted_touch_50pct_30m": float(touch_50_probability[source_index]),
                "entry_score": float(entry_score[source_index]),
            }
            for name in CANONICAL_TARGETS:
                actual = regression_truths[name][source_index]
                row[f"actual_{name}"] = "" if not np.isfinite(actual) else float(actual)
                row[f"predicted_{name}"] = float(regression_predictions[name][source_index])
            writer.writerow(row)
    print(json.dumps({"status": report["status"], "rows": report["rows"], "output": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
