#!/usr/bin/env python3
"""Compare mixed-campaign training with initial-launch-only training.

The chronological boundaries and model hyperparameters remain fixed.  The
experiment answers two separate questions on the same later test period:

1. unseen-launch generalization: initial campaign of a mint absent from train;
2. launch-to-reactivation transfer: later campaigns after launch-only training.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
from joblib import Parallel, delayed, parallel_backend
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler

from train_trajectory_lightgbm_v3 import (
    CLASSES,
    complete_probabilities as lgb_complete_probabilities,
    model_parameters,
    platt_calibrate,
    temperature_calibrate,
)
from train_trajectory_logistic_v2 import (
    RETURN_BIN_EDGES,
    balanced_weights,
    binary_metrics,
    campaign_groups,
    chronological_masks,
    complete_probabilities as logistic_complete_probabilities,
    fit_model as fit_logistic,
    multiclass_metrics,
)


DATASET = Path("data/ml_model/trajectory_v3_aug24_usd.npz")
MIXED_LOGISTIC = Path(
    "data/ml_model/models/trajectory_logistic_v3_aug24_usd_baseline"
)
MIXED_LIGHTGBM = Path(
    "data/ml_model/models/trajectory_lightgbm_v3_aug24_usd_challenger"
)
OUTPUT = Path("data/ml_model/models/campaign_transfer_aug24.json")
HORIZONS = (30, 60, 120, 300)


def apply_temperature(probability: np.ndarray, temperature: float) -> np.ndarray:
    logits = np.log(np.clip(probability, 1e-12, 1.0)) / temperature
    logits -= logits.max(axis=1, keepdims=True)
    values = np.exp(logits)
    return values / values.sum(axis=1, keepdims=True)


def apply_platt(probability: np.ndarray, calibrator: Any) -> np.ndarray:
    clipped = np.clip(probability, 1e-7, 1.0 - 1e-7)
    logits = np.log(clipped / (1.0 - clipped)).reshape(-1, 1)
    return calibrator.predict_proba(logits)[:, 1]


def evaluate(
    terminal_truth: np.ndarray,
    up_truth: np.ndarray,
    down_truth: np.ndarray,
    terminal_probability: np.ndarray,
    up_probability: np.ndarray,
    down_probability: np.ndarray,
    mask: np.ndarray,
    cohort_weights: np.ndarray,
) -> dict[str, Any]:
    natural = {
        "rows": int(mask.sum()),
        "terminal_log_loss": multiclass_metrics(
            terminal_truth[mask], terminal_probability[mask]
        )["log_loss"],
        "up50": binary_metrics(up_truth[mask], up_probability[mask]),
        "down20": binary_metrics(down_truth[mask], down_probability[mask]),
    }
    balanced = {
        "terminal": multiclass_metrics(
            terminal_truth[mask], terminal_probability[mask], weights=cohort_weights
        ),
        "up50": binary_metrics(
            up_truth[mask], up_probability[mask], weights=cohort_weights
        ),
        "down20": binary_metrics(
            down_truth[mask], down_probability[mask], weights=cohort_weights
        ),
    }
    natural["campaign_balanced"] = balanced
    return natural


def train_and_evaluate_horizon(
    horizon: int,
    x_raw: np.ndarray,
    y: np.ndarray,
    feature_names: list[str],
    target_names: list[str],
    train_launch: np.ndarray,
    validation_launch: np.ndarray,
    test_launch: np.ndarray,
    test_reactivation: np.ndarray,
    test_reactivation_unseen: np.ndarray,
    launch_train_weights: np.ndarray,
    cohort_weights: dict[str, np.ndarray],
) -> dict[str, Any]:
    def target(name: str) -> np.ndarray:
        return y[:, target_names.index(name)]

    terminal_return = target(f"terminal_return_{horizon}s")
    terminal_truth = np.digitize(
        terminal_return, RETURN_BIN_EDGES[1:-1], right=False
    ).astype(np.int16)
    up_truth = target(f"mfe_p50_{horizon}s").astype(np.int8)
    down_truth = target(f"mae_m20_{horizon}s").astype(np.int8)

    finite_train = np.isfinite(x_raw[train_launch])
    available = finite_train.any(axis=0)
    variable = np.nanvar(x_raw[train_launch][:, available], axis=0) > 1e-14
    indices = np.flatnonzero(available)[variable]
    x_launch = x_raw[:, indices]
    launch_feature_names = [feature_names[index] for index in indices]

    imputer = SimpleImputer(strategy="median").fit(x_launch[train_launch])
    x_logistic = imputer.transform(x_launch)
    scaler = StandardScaler().fit(
        x_logistic[train_launch], sample_weight=launch_train_weights
    )
    x_logistic = scaler.transform(x_logistic).astype(np.float32, copy=False)

    launch_logistic_models = {
        "terminal": fit_logistic(
            x_logistic, terminal_truth, train_launch, launch_train_weights
        ),
        "up": fit_logistic(x_logistic, up_truth, train_launch, launch_train_weights),
        "down": fit_logistic(x_logistic, down_truth, train_launch, launch_train_weights),
    }
    launch_logistic_probability = {
        "terminal": logistic_complete_probabilities(
            launch_logistic_models["terminal"], x_logistic, CLASSES
        ),
        "up": launch_logistic_models["up"].predict_proba(x_logistic)[:, 1],
        "down": launch_logistic_models["down"].predict_proba(x_logistic)[:, 1],
    }

    launch_lgb_models: dict[str, Any] = {}
    distribution = lgb.LGBMClassifier(**model_parameters("multiclass"))
    distribution.fit(
        x_launch[train_launch], terminal_truth[train_launch],
        sample_weight=launch_train_weights,
        eval_set=[(x_launch[validation_launch], terminal_truth[validation_launch])],
        callbacks=[lgb.early_stopping(30, verbose=False)],
    )
    raw_validation = lgb_complete_probabilities(distribution, x_launch[validation_launch])
    raw_all = lgb_complete_probabilities(distribution, x_launch)
    _, temperature = temperature_calibrate(
        raw_validation, terminal_truth[validation_launch], raw_validation
    )
    launch_lgb_probability = {
        "terminal": apply_temperature(raw_all, temperature),
    }
    launch_lgb_models["terminal"] = distribution
    for key, truth in (("up", up_truth), ("down", down_truth)):
        model = lgb.LGBMClassifier(**model_parameters("binary"))
        model.fit(
            x_launch[train_launch], truth[train_launch],
            sample_weight=launch_train_weights,
            eval_set=[(x_launch[validation_launch], truth[validation_launch])],
            callbacks=[lgb.early_stopping(30, verbose=False)],
        )
        raw_validation = model.predict_proba(x_launch[validation_launch])[:, 1]
        raw_all = model.predict_proba(x_launch)[:, 1]
        _, calibrator = platt_calibrate(
            raw_validation, truth[validation_launch], raw_validation
        )
        launch_lgb_probability[key] = apply_platt(raw_all, calibrator)
        launch_lgb_models[key] = model

    mixed_preprocessor = joblib.load(MIXED_LOGISTIC / "preprocessor.joblib")
    mixed_selected = mixed_preprocessor["selected_feature_indices"]
    mixed_x = mixed_preprocessor["imputer"].transform(x_raw[:, mixed_selected])
    mixed_x = mixed_preprocessor["scaler"].transform(mixed_x).astype(np.float32)
    mixed_logistic_models = {
        "terminal": joblib.load(MIXED_LOGISTIC / f"terminal_distribution_{horizon}s.joblib"),
        "up": joblib.load(MIXED_LOGISTIC / f"mfe_at_least_50pct_{horizon}s.joblib"),
        "down": joblib.load(MIXED_LOGISTIC / f"mae_at_most_minus20pct_{horizon}s.joblib"),
    }
    mixed_logistic_probability = {
        "terminal": logistic_complete_probabilities(
            mixed_logistic_models["terminal"], mixed_x, CLASSES
        ),
        "up": mixed_logistic_models["up"].predict_proba(mixed_x)[:, 1],
        "down": mixed_logistic_models["down"].predict_proba(mixed_x)[:, 1],
    }

    mixed_report = json.loads((MIXED_LIGHTGBM / "report.json").read_text())
    mixed_names = mixed_report["features_used"]
    name_to_index = {name: index for index, name in enumerate(feature_names)}
    mixed_lgb_x = x_raw[:, [name_to_index[name] for name in mixed_names]]
    mixed_distribution_artifact = joblib.load(
        MIXED_LIGHTGBM / f"terminal_distribution_{horizon}s.joblib"
    )
    mixed_lgb_probability = {
        "terminal": apply_temperature(
            lgb_complete_probabilities(
                mixed_distribution_artifact["model"], mixed_lgb_x
            ),
            float(mixed_distribution_artifact["temperature"]),
        )
    }
    for key, filename in (
        ("up", f"mfe_at_least_50pct_{horizon}s.joblib"),
        ("down", f"mae_at_most_minus20pct_{horizon}s.joblib"),
    ):
        artifact = joblib.load(MIXED_LIGHTGBM / filename)
        raw = artifact["model"].predict_proba(mixed_lgb_x)[:, 1]
        mixed_lgb_probability[key] = apply_platt(raw, artifact["calibrator"])

    cohorts = {
        "unseen_initial_launch": test_launch,
        "later_reactivation": test_reactivation,
        "later_reactivation_unseen_mint": test_reactivation_unseen,
    }
    result: dict[str, Any] = {
        "horizon_seconds": horizon,
        "launch_only_feature_count": len(launch_feature_names),
        "launch_only_features": launch_feature_names,
        "results": {},
    }
    for cohort_name, mask in cohorts.items():
        result["results"][cohort_name] = {}
        for model_name, probability in (
            ("mixed_logistic", mixed_logistic_probability),
            ("launch_only_logistic", launch_logistic_probability),
            ("mixed_lightgbm", mixed_lgb_probability),
            ("launch_only_lightgbm", launch_lgb_probability),
        ):
            result["results"][cohort_name][model_name] = evaluate(
                terminal_truth, up_truth, down_truth,
                probability["terminal"], probability["up"], probability["down"], mask,
                cohort_weights[cohort_name],
            )
    return result


def main() -> int:
    manifest = json.loads(DATASET.with_suffix(".manifest.json").read_text())
    with np.load(DATASET) as values:
        x = values["features"].astype(np.float32)
        y = values["targets"].astype(np.float32)
        epochs = values["observation_epoch"]
        starts = values["campaign_start_epoch"]
        mint_codes = values["mint_code"]
        ordinals = values["campaign_ordinal"]
    groups, spans = campaign_groups(mint_codes, starts, epochs)
    masks, boundaries = chronological_masks(groups, spans)
    launch = ordinals == 0
    reactivation = ordinals > 0
    train_launch = masks["train"] & launch
    validation_launch = masks["validation"] & launch
    test_launch = masks["test"] & launch
    test_reactivation = masks["test"] & reactivation
    known_launch_mints = set(
        mint_codes[(masks["train"] | masks["validation"]) & launch].tolist()
    )
    test_reactivation_unseen = test_reactivation & np.asarray([
        int(mint) not in known_launch_mints for mint in mint_codes
    ])
    launch_train_weights = balanced_weights(groups, train_launch)
    cohort_weights = {
        "unseen_initial_launch": balanced_weights(groups, test_launch),
        "later_reactivation": balanced_weights(groups, test_reactivation),
        "later_reactivation_unseen_mint": balanced_weights(
            groups, test_reactivation_unseen
        ),
    }
    feature_names = list(manifest["feature_names"])
    target_names = list(manifest["target_names"])

    with parallel_backend("loky", inner_max_num_threads=2):
        horizons = Parallel(n_jobs=4, max_nbytes="32M")(
            delayed(train_and_evaluate_horizon)(
                horizon, x, y, feature_names, target_names,
                train_launch, validation_launch, test_launch, test_reactivation,
                test_reactivation_unseen, launch_train_weights, cohort_weights,
            )
            for horizon in HORIZONS
        )
    output = {
        "experiment": "mixed_campaign_vs_initial_launch_only",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_version": manifest["dataset_version"],
        "chronological_boundaries": boundaries,
        "cohort_rows": {
            "train_initial_launch": int(train_launch.sum()),
            "validation_initial_launch": int(validation_launch.sum()),
            "test_unseen_initial_launch": int(test_launch.sum()),
            "test_later_reactivation": int(test_reactivation.sum()),
            "test_later_reactivation_unseen_mint": int(test_reactivation_unseen.sum()),
        },
        "cohort_campaigns": {
            name: int(len(np.unique(np.column_stack((mint_codes[mask], starts[mask])), axis=0)))
            for name, mask in (
                ("train_initial_launch", train_launch),
                ("validation_initial_launch", validation_launch),
                ("test_unseen_initial_launch", test_launch),
                ("test_later_reactivation", test_reactivation),
                ("test_later_reactivation_unseen_mint", test_reactivation_unseen),
            )
        },
        "important_limitations": [
            "This is still one day and the August 24 test period is already inspected.",
            "Initial-launch test mints are absent from launch-only training by construction.",
            "Reactivation includes both mints with and without earlier train-period history; the model has no mint ID, but static features may recur.",
            "The unseen-mint reactivation subgroup excludes mints present in launch training or validation.",
            "Rows within campaigns overlap and metrics are predictive, not executable PnL.",
        ],
        "horizons": horizons,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "status": "complete", "output": str(OUTPUT),
        "cohort_rows": output["cohort_rows"],
        "cohort_campaigns": output["cohort_campaigns"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
