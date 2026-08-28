#!/usr/bin/env python3
"""Explain one stored trajectory prediction in human-readable JSON."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path("data/ml_model/models/trajectory_baseline_v1/model.joblib"))
    parser.add_argument("--dataset-db", type=Path, default=Path("data/ml_model/trajectory.sqlite"))
    parser.add_argument("--mint", required=True)
    parser.add_argument("--at", help="UTC ISO timestamp; defaults to the mint's latest observation")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    bundle = joblib.load(args.model)
    features = list(bundle["features"])
    requested_epoch = (
        int(datetime.fromisoformat(args.at.replace("Z", "+00:00")).timestamp())
        if args.at else None
    )
    conn = sqlite3.connect(f"file:{args.dataset_db.resolve()}?mode=ro", uri=True)
    columns = [
        "observation_epoch", *features, "future_mfe_300s", "future_mae_300s",
        "up50_before_down20_300s", "down20_before_up50_300s",
    ]
    if requested_epoch is None:
        where = "mint=?"
        params = (args.mint,)
    else:
        where = "mint=? AND observation_epoch<=?"
        params = (args.mint, requested_epoch)
    row = conn.execute(
        "SELECT " + ",".join(columns) + " FROM trajectory_observations WHERE "
        + where + " ORDER BY observation_epoch DESC LIMIT 1",
        params,
    ).fetchone()
    conn.close()
    if row is None:
        raise RuntimeError("no matching stored observation")
    epoch = int(row[0])
    x = np.asarray(row[1:1 + len(features)], dtype=float).reshape(1, -1)
    up = float(bundle["up_model"].predict_proba(x)[0, 1])
    down = float(bundle["down_model"].predict_proba(x)[0, 1])
    medians = np.asarray(bundle["train_feature_medians"], dtype=float)
    sensitivities = []
    for index, name in enumerate(features):
        counterfactual = x.copy()
        counterfactual[0, index] = medians[index]
        counterfactual_up = float(bundle["up_model"].predict_proba(counterfactual)[0, 1])
        sensitivities.append({
            "feature": name,
            "observed_value": float(x[0, index]),
            "training_median": float(medians[index]),
            "up_probability_delta_vs_median_substitution": up - counterfactual_up,
            "definition": bundle["feature_descriptions"][name],
        })
    actual_start = 1 + len(features)
    payload = {
        "warning": bundle["report"]["warning"],
        "mint": args.mint,
        "observation_utc": datetime.fromtimestamp(epoch, timezone.utc).isoformat(),
        "predictions": {
            "p_up50_before_down20_next_5m": up,
            "p_down20_before_up50_next_5m": down,
            "expected_mfe_next_5m": float(bundle["mfe_model"].predict(x)[0]),
            "expected_mae_next_5m": float(bundle["mae_model"].predict(x)[0]),
        },
        "actual_future_for_research_only": {
            "mfe_next_5m": float(row[actual_start]),
            "mae_next_5m": float(row[actual_start + 1]),
            "up50_before_down20": int(row[actual_start + 2]),
            "down20_before_up50": int(row[actual_start + 3]),
        },
        "strongest_local_sensitivities": sorted(
            sensitivities,
            key=lambda item: abs(item["up_probability_delta_vs_median_substitution"]),
            reverse=True,
        )[:10],
        "explanation_note": (
            "Sensitivity is an inspectable counterfactual, not a causal claim: it shows how the "
            "+50% probability changes when one input is replaced by its training median."
        ),
    }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
