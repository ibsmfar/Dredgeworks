#!/usr/bin/env python3
"""Train an inspectable chronological baseline on causal trajectory rows."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    log_loss,
    mean_absolute_error,
    roc_auc_score,
)

from build_trajectory_dataset import DATASET_VERSION, FEATURE_COLUMNS, FEATURE_DESCRIPTIONS


DEFAULT_DATASET_DB = Path("data/ml_model/trajectory.sqlite")
DEFAULT_OUTPUT_DIR = Path("data/ml_model/models/trajectory_baseline_v1")
MODEL_VERSION = "trajectory_baseline_v1"
RANDOM_STATE = 4104


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-db", type=Path, default=DEFAULT_DATASET_DB)
    parser.add_argument("--dataset-version", default=DATASET_VERSION)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--allow-single-day-smoke",
        action="store_true",
        help="fit a pipeline smoke test that must not be treated as evidence of edge",
    )
    return parser.parse_args()


def classification_metrics(y: np.ndarray, probability: np.ndarray) -> dict[str, Any]:
    clipped = np.clip(probability, 1e-6, 1 - 1e-6)
    metrics: dict[str, Any] = {
        "rows": int(len(y)),
        "positives": int(y.sum()),
        "prevalence": float(y.mean()),
        "brier": float(brier_score_loss(y, clipped)),
        "log_loss": float(log_loss(y, clipped, labels=[0, 1])),
    }
    if len(np.unique(y)) == 2:
        metrics["roc_auc"] = float(roc_auc_score(y, clipped))
        metrics["average_precision"] = float(average_precision_score(y, clipped))
    else:
        metrics["roc_auc"] = None
        metrics["average_precision"] = None
    cutoff = float(np.quantile(clipped, 0.9))
    selected = clipped >= cutoff
    metrics["top_decile_probability_cutoff"] = cutoff
    metrics["top_decile_rows"] = int(selected.sum())
    metrics["top_decile_hit_rate"] = float(y[selected].mean()) if selected.any() else None
    calibration: list[dict[str, Any]] = []
    for lower in np.linspace(0.0, 0.9, 10):
        upper = lower + 0.1
        mask = (clipped >= lower) & (clipped < upper if upper < 1 else clipped <= upper)
        if mask.any():
            calibration.append({
                "probability_range": [round(float(lower), 1), round(float(upper), 1)],
                "rows": int(mask.sum()),
                "mean_prediction": float(clipped[mask].mean()),
                "observed_rate": float(y[mask].mean()),
            })
    metrics["calibration_bins"] = calibration
    return metrics


def markdown_table(rows: list[dict[str, Any]], columns: list[str]) -> str:
    header = "| " + " | ".join(columns) + " |"
    divider = "| " + " | ".join("---" for _ in columns) + " |"
    body = [
        "| " + " | ".join(str(row.get(column, "")) for column in columns) + " |"
        for row in rows
    ]
    return "\n".join([header, divider, *body])


def load_rows(conn: sqlite3.Connection, dataset_version: str) -> tuple[list[str], np.ndarray, dict[str, np.ndarray]]:
    columns = [
        "mint", "migrated_epoch", "observation_epoch", *FEATURE_COLUMNS,
        "future_mfe_300s", "future_mae_300s",
        "up50_before_down20_300s", "down20_before_up50_300s",
    ]
    rows = conn.execute(
        "SELECT " + ",".join(columns) + " FROM trajectory_observations "
        "WHERE dataset_version=? ORDER BY observation_epoch,mint",
        (dataset_version,),
    ).fetchall()
    if not rows:
        raise RuntimeError("dataset has no rows")
    mints = [str(row[0]) for row in rows]
    migrated = np.asarray([int(row[1]) for row in rows], dtype=np.int64)
    observed = np.asarray([int(row[2]) for row in rows], dtype=np.int64)
    feature_start = 3
    feature_end = feature_start + len(FEATURE_COLUMNS)
    x = np.asarray([row[feature_start:feature_end] for row in rows], dtype=np.float64)
    targets = {
        "migrated_epoch": migrated,
        "observation_epoch": observed,
        "mfe": np.asarray([float(row[feature_end]) for row in rows]),
        "mae": np.asarray([float(row[feature_end + 1]) for row in rows]),
        "up": np.asarray([int(row[feature_end + 2]) for row in rows]),
        "down": np.asarray([int(row[feature_end + 3]) for row in rows]),
    }
    return mints, x, targets


def strict_chronological_masks(
    mints: list[str], migrated: np.ndarray, observed: np.ndarray
) -> tuple[dict[str, np.ndarray], dict[str, int]]:
    first_migration: dict[str, int] = {}
    for mint, epoch in zip(mints, migrated, strict=True):
        first_migration[mint] = min(first_migration.get(mint, int(epoch)), int(epoch))
    ordered = sorted(first_migration.items(), key=lambda row: (row[1], row[0]))
    if len(ordered) < 10:
        raise RuntimeError("not enough independent mints for chronological splits")
    train_index = max(1, int(len(ordered) * 0.60))
    validation_index = max(train_index + 1, int(len(ordered) * 0.80))
    train_end = ordered[train_index][1]
    validation_end = ordered[min(validation_index, len(ordered) - 1)][1]
    train_mints = {mint for mint, epoch in ordered if epoch < train_end}
    validation_mints = {mint for mint, epoch in ordered if train_end <= epoch < validation_end}
    test_mints = {mint for mint, epoch in ordered if epoch >= validation_end}
    mint_array = np.asarray(mints, dtype=object)
    masks = {
        "train": np.asarray(
            [mint in train_mints for mint in mint_array], dtype=bool
        ) & (observed < train_end),
        "validation": np.asarray(
            [mint in validation_mints for mint in mint_array], dtype=bool
        ) & (observed >= train_end) & (observed < validation_end),
        "test": np.asarray(
            [mint in test_mints for mint in mint_array], dtype=bool
        ) & (observed >= validation_end),
    }
    if any(mask.sum() == 0 for mask in masks.values()):
        raise RuntimeError("one or more chronological splits are empty")
    return masks, {"train_end_epoch": train_end, "validation_end_epoch": validation_end}


def per_mint_weights(mints: list[str], mask: np.ndarray) -> np.ndarray:
    selected = np.asarray(mints, dtype=object)[mask]
    unique, counts = np.unique(selected, return_counts=True)
    count_by_mint = dict(zip(unique, counts, strict=True))
    weights = np.asarray([1.0 / count_by_mint[mint] for mint in selected], dtype=float)
    return weights / weights.mean()


def main() -> int:
    args = parse_args()
    uri = f"file:{args.dataset_db.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    metadata_row = conn.execute(
        "SELECT * FROM dataset_metadata WHERE dataset_version=?", (args.dataset_version,)
    ).fetchone()
    if metadata_row is None:
        raise RuntimeError("missing dataset metadata")
    distinct_days = int(conn.execute(
        "SELECT COUNT(DISTINCT date(observation_epoch,'unixepoch')) "
        "FROM trajectory_observations WHERE dataset_version=?",
        (args.dataset_version,),
    ).fetchone()[0])
    if distinct_days < 3 and not args.allow_single_day_smoke:
        raise RuntimeError(
            "fewer than three observation days; use --allow-single-day-smoke only to test plumbing"
        )
    mints, x, targets = load_rows(conn, args.dataset_version)
    conn.close()
    masks, boundaries = strict_chronological_masks(
        mints, targets["migrated_epoch"], targets["observation_epoch"]
    )
    train = masks["train"]
    weights = per_mint_weights(mints, train)
    classifier_params = {
        "learning_rate": 0.06,
        "max_iter": 180,
        "max_leaf_nodes": 31,
        "min_samples_leaf": 40,
        "l2_regularization": 1.0,
        "early_stopping": True,
        "random_state": RANDOM_STATE,
    }
    regressor_params = {
        "learning_rate": 0.06,
        "max_iter": 180,
        "max_leaf_nodes": 31,
        "min_samples_leaf": 40,
        "l2_regularization": 1.0,
        "early_stopping": True,
        "random_state": RANDOM_STATE,
        "loss": "absolute_error",
    }
    up_model = HistGradientBoostingClassifier(**classifier_params)
    down_model = HistGradientBoostingClassifier(**classifier_params)
    mfe_model = HistGradientBoostingRegressor(**regressor_params)
    mae_model = HistGradientBoostingRegressor(**regressor_params)
    up_model.fit(x[train], targets["up"][train], sample_weight=weights)
    down_model.fit(x[train], targets["down"][train], sample_weight=weights)
    mfe_model.fit(x[train], targets["mfe"][train], sample_weight=weights)
    mae_model.fit(x[train], targets["mae"][train], sample_weight=weights)

    report: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "dataset_version": args.dataset_version,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "plumbing_smoke_test" if distinct_days < 3 else "research_baseline",
        "production_eligible": False,
        "warning": (
            "Single-day results test plumbing only and are not evidence of edge."
            if distinct_days < 3 else
            "Research model only; untouched multi-day walk-forward evidence is required."
        ),
        "feature_columns": FEATURE_COLUMNS,
        "feature_contract": "all features use information at or before observation_epoch",
        "target_contract": "labels use the following 300 seconds inside continuously decoded coverage",
        "source_quality": json.loads(str(metadata_row["source_quality_json"])),
        "split_contract": "strict chronological boundaries and disjoint mints; boundary-crossing rows are purged",
        "split_boundaries": boundaries,
        "hyperparameters": {
            "classifier": classifier_params,
            "regressor": regressor_params,
        },
        "metrics": {},
    }
    train_feature_medians = np.median(x[train], axis=0)
    train_up_prevalence = float(np.average(targets["up"][train], weights=weights))
    train_down_prevalence = float(np.average(targets["down"][train], weights=weights))
    for split, mask in masks.items():
        up_probability = up_model.predict_proba(x[mask])[:, 1]
        down_probability = down_model.predict_proba(x[mask])[:, 1]
        report["metrics"][split] = {
            "mints": int(len(set(np.asarray(mints, dtype=object)[mask]))),
            "rows": int(mask.sum()),
            "up50_before_down20": classification_metrics(targets["up"][mask], up_probability),
            "down20_before_up50": classification_metrics(targets["down"][mask], down_probability),
            "constant_baseline_up_brier": float(
                brier_score_loss(targets["up"][mask], np.full(mask.sum(), train_up_prevalence))
            ),
            "constant_baseline_down_brier": float(
                brier_score_loss(targets["down"][mask], np.full(mask.sum(), train_down_prevalence))
            ),
            "mfe_mean_absolute_error": float(mean_absolute_error(targets["mfe"][mask], mfe_model.predict(x[mask]))),
            "mae_mean_absolute_error": float(mean_absolute_error(targets["mae"][mask], mae_model.predict(x[mask]))),
        }

    test_indices = np.flatnonzero(masks["test"])
    rng = np.random.default_rng(RANDOM_STATE)
    if len(test_indices) > 5_000:
        test_indices = rng.choice(test_indices, size=5_000, replace=False)
    importance = permutation_importance(
        up_model,
        x[test_indices],
        targets["up"][test_indices],
        scoring="neg_brier_score",
        n_repeats=3,
        random_state=RANDOM_STATE,
    )
    importance_rows = sorted(
        [
            {
                "feature": name,
                "importance_mean": float(mean),
                "importance_std": float(std),
            }
            for name, mean, std in zip(
                FEATURE_COLUMNS, importance.importances_mean, importance.importances_std, strict=True
            )
        ],
        key=lambda row: row["importance_mean"],
        reverse=True,
    )
    report["permutation_importance_up_model"] = importance_rows
    test_probability = up_model.predict_proba(x[masks["test"]])[:, 1]
    test_actual = targets["up"][masks["test"]]
    test_mints = np.asarray(mints, dtype=object)[masks["test"]]
    test_epochs = targets["observation_epoch"][masks["test"]]
    example_rows = [
        {
            "mint": str(test_mints[index]),
            "observation_utc": datetime.fromtimestamp(
                int(test_epochs[index]), timezone.utc
            ).isoformat(),
            "predicted_up50_before_down20": float(test_probability[index]),
            "actual": int(test_actual[index]),
            "absolute_error": float(abs(test_probability[index] - test_actual[index])),
        }
        for index in range(len(test_probability))
    ]
    report["best_calibrated_examples"] = sorted(
        example_rows, key=lambda row: row["absolute_error"]
    )[:10]
    report["worst_errors"] = sorted(
        example_rows, key=lambda row: row["absolute_error"], reverse=True
    )[:10]
    fingerprint_payload = json.dumps({
        "dataset_version": args.dataset_version,
        "rows": len(x),
        "mints": len(set(mints)),
        "first_observation": int(targets["observation_epoch"].min()),
        "last_observation": int(targets["observation_epoch"].max()),
        "features": FEATURE_COLUMNS,
    }, sort_keys=True).encode()
    report["dataset_fingerprint"] = hashlib.sha256(fingerprint_payload).hexdigest()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "model_version": MODEL_VERSION,
            "dataset_version": args.dataset_version,
            "features": FEATURE_COLUMNS,
            "feature_descriptions": FEATURE_DESCRIPTIONS,
            "train_feature_medians": train_feature_medians,
            "up_model": up_model,
            "down_model": down_model,
            "mfe_model": mfe_model,
            "mae_model": mae_model,
            "report": report,
        },
        args.output_dir / "model.joblib",
    )
    (args.output_dir / "model_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    metric_rows = []
    for split, values in report["metrics"].items():
        metric_rows.append({
            "split": split,
            "mints": values["mints"],
            "rows": values["rows"],
            "up prevalence": f"{values['up50_before_down20']['prevalence']:.3f}",
            "up AP": (
                f"{values['up50_before_down20']['average_precision']:.3f}"
                if values['up50_before_down20']['average_precision'] is not None else "n/a"
            ),
            "up Brier": f"{values['up50_before_down20']['brier']:.3f}",
            "naive Brier": f"{values['constant_baseline_up_brier']:.3f}",
            "top 10% hit": f"{values['up50_before_down20']['top_decile_hit_rate']:.3f}",
        })
    importance_display = [
        {
            "feature": row["feature"],
            "importance": f"{row['importance_mean']:.6f}",
        }
        for row in importance_rows[:15]
    ]
    card = f"""# Trajectory baseline model card

## Status

**{report['status']} — not eligible for live or paper deployment.**

{report['warning']}

## What it predicts

- Probability of reaching +50% before -20% during the next five minutes.
- Probability of reaching -20% before +50% during the next five minutes.
- Expected five-minute maximum favorable and adverse movement.

## Data and leakage controls

- Dataset: `{args.dataset_version}`
- Fingerprint: `{report['dataset_fingerprint']}`
- Inputs use only transactions at or before the prediction timestamp.
- Labels use only later transactions inside continuously decoded coverage.
- Splits are chronological and mint-disjoint.
- Rows crossing a split boundary are purged rather than shared.
- Each mint receives equal aggregate training weight so one hyperactive coin cannot dominate.
- Source decoder quality: `{json.dumps(report['source_quality'], sort_keys=True)}`

## Chronological performance

{markdown_table(metric_rows, ['split','mints','rows','up prevalence','up AP','up Brier','naive Brier','top 10% hit'])}

## Most influential inputs for the +50% model

Permutation importance measures how much test performance deteriorates when one input is shuffled.

{markdown_table(importance_display, ['feature','importance'])}

## Exact feature list

""" + "\n".join(
        f"- `{name}` — {FEATURE_DESCRIPTIONS[name]}" for name in FEATURE_COLUMNS
    ) + """

## Concrete test examples

The machine-readable `model_report.json` includes ten best-calibrated examples and ten worst errors, with mint, prediction time, probability, and actual outcome. These are deliberately exposed so model failure is inspectable coin by coin.
"""
    (args.output_dir / "MODEL_CARD.md").write_text(card)
    print(json.dumps({
        "status": report["status"],
        "rows": len(x),
        "mints": len(set(mints)),
        "distinct_days": distinct_days,
        "output_dir": str(args.output_dir),
        "production_eligible": False,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
