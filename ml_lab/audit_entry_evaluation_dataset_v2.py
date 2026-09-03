#!/usr/bin/env python3
"""Fail-closed audit for the canonical Entry Evaluation dataset."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

DEFAULT_DATASET = Path("data/entry_evaluation_model_v1/training_v2/dataset.npz")
DEFAULT_OUTPUT = Path("data/entry_evaluation_model_v1/training_v2/data_audit.json")
FORBIDDEN = {
    "candidate_episode_id", "episode_id", "run_id", "mint", "symbol", "status",
    "observation_epoch", "observation_start_epoch", "observation_end_epoch",
    "outcome", "target", "mfe_30m", "mae_30m", "terminal_return_30m",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    root = args.dataset.parent
    feature_names = json.loads((root / "feature_names.json").read_text())
    target_names = json.loads((root / "target_names.json").read_text())
    metadata = [json.loads(line) for line in (root / "metadata.jsonl").open() if line.strip()]
    with np.load(args.dataset, allow_pickle=False) as data:
        X = data["X"].astype(np.float64)
        y = data["y"].astype(np.float64)
        split = data["split_code"].astype(np.int8)
        ids = data["candidate_episode_id"].astype(np.int64)
        times = data["observation_epoch"].astype(np.int64)

    hard: list[str] = []
    warnings: list[str] = []
    if not (len(X) == len(y) == len(metadata) == len(ids) == len(times)):
        hard.append("row-aligned artifacts have unequal lengths")
    if len(np.unique(ids)) != len(ids):
        hard.append("candidate IDs are duplicated")
    mints = [row["mint"] for row in metadata]
    if len(set(mints)) != len(mints):
        hard.append("mints are duplicated; more than one observation per coin")
    if X.shape[1] != len(feature_names) or y.shape[1] != len(target_names):
        hard.append("matrix widths do not match declared schemas")
    leaked = [name for name in feature_names if name in FORBIDDEN or any(token in name for token in ("future", "outcome_", "target_"))]
    if leaked:
        hard.append(f"target/future fields leaked into features: {leaked[:20]}")
    if not set(split.tolist()).issubset({0, 1, 2}):
        hard.append("unknown chronological split codes")
    for left, right in ((0, 1), (1, 2)):
        if times[split == left].max() > times[split == right].min():
            hard.append(f"split {left} overlaps split {right} in time")
    for row in metadata:
        if row["observation_end_epoch"] - row["observation_start_epoch"] not in (239, 240, 241):
            hard.append(f"candidate {row['candidate_episode_id']} observation is not four minutes")
            break
        if row["outcome_end_epoch_exclusive"] - row["outcome_start_epoch"] not in (1800, 1801):
            hard.append(f"candidate {row['candidate_episode_id']} outcome is not thirty minutes")
            break
        if row["outcome_start_epoch"] < row["observation_end_epoch"] - 1:
            hard.append(f"candidate {row['candidate_episode_id']} outcome overlaps observation")
            break
        if not row.get("helius_flow_query_complete"):
            hard.append(f"candidate {row['candidate_episode_id']} lacks complete four-minute query")
            break

    indices = {name: target_names.index(name) for name in target_names}
    mfe = y[:, indices["mfe_30m"]]
    mae = y[:, indices["mae_30m"]]
    terminal = y[:, indices["terminal_return_30m"]]
    peak = y[:, indices["peak_minute_30m"]]
    activity = y[:, indices["has_swaps_30m"]]
    finite = np.isfinite(mfe) & np.isfinite(mae) & np.isfinite(terminal) & np.isfinite(peak)
    partial = (
        np.isfinite(mfe).astype(int) + np.isfinite(mae).astype(int)
        + np.isfinite(terminal).astype(int) + np.isfinite(peak).astype(int)
    )
    if np.any((partial != 0) & (partial != 4)):
        hard.append("continuous target rows are only partially populated")
    tolerance = 1e-7
    if np.any(mae[finite] > terminal[finite] + tolerance):
        hard.append("terminal return lies below MAE")
    if np.any(terminal[finite] > mfe[finite] + tolerance):
        hard.append("terminal return lies above MFE")
    if np.any(mae[finite] < -1.000001) or np.any(mfe[finite] < -1.000001):
        hard.append("price return below -100 percent")
    if np.any((peak[finite] < 0) | (peak[finite] > 29)):
        hard.append("peak minute outside 0..29")
    if not np.all(np.isin(activity, [0.0, 1.0])):
        hard.append("activity target is not binary and complete")
    extreme_rows = np.flatnonzero(finite & ((mfe > 100) | (np.abs(terminal) > 100) | (mae > 100)))
    if len(extreme_rows):
        warnings.append(f"{len(extreme_rows)} rows exceed a 100x thirty-minute return and require named review")

    missing_by_split: dict[str, Any] = {}
    for code, name in ((0, "train"), (1, "validation"), (2, "test")):
        mask = split == code
        missing_by_split[name] = {
            "rows": int(mask.sum()),
            "feature_missing_fraction": float(np.mean(~np.isfinite(X[mask]))),
            "continuous_target_rows": int(np.sum(finite & mask)),
            "activity_rate": float(np.mean(activity[mask])),
        }
    train_missing = np.mean(~np.isfinite(X[split == 0]), axis=0)
    test_missing = np.mean(~np.isfinite(X[split == 2]), axis=0)
    drift_order = np.argsort(np.abs(test_missing - train_missing))[::-1]
    missingness_drift = [{
        "feature": feature_names[index],
        "train_missing": float(train_missing[index]),
        "test_missing": float(test_missing[index]),
        "absolute_change": float(abs(test_missing[index] - train_missing[index])),
    } for index in drift_order[:30]]
    if missingness_drift and missingness_drift[0]["absolute_change"] > 0.40:
        warnings.append("feature availability changes by over 40 percentage points between train and test")

    mcap_name = "candidate_log1p_mcap_usd"
    mcap_index = feature_names.index(mcap_name)
    mcap = np.expm1(X[:, mcap_index])
    out_of_scope = (mcap < 120_000) | (mcap > 7_000_000)
    if np.mean(out_of_scope) > 0.25:
        warnings.append(f"{int(out_of_scope.sum())} rows are outside the current $120K-$7M live gate")
    extreme_detail = [{
        "candidate_episode_id": int(ids[index]), "mint": metadata[index]["mint"],
        "symbol": metadata[index].get("symbol"), "split": metadata[index]["split"],
        "mfe_30m": float(mfe[index]), "mae_30m": float(mae[index]),
        "terminal_return_30m": float(terminal[index]),
    } for index in extreme_rows]
    baseline_lags = np.asarray([
        row["observation_end_epoch"] - row["baseline_epoch"]
        for row in metadata if row.get("baseline_epoch") is not None
    ], dtype=np.float64)
    split_dates = {}
    for code, name in ((0, "train"), (1, "validation"), (2, "test")):
        mask = split == code
        split_dates[name] = {
            "first_epoch": int(times[mask].min()),
            "last_epoch": int(times[mask].max()),
        }
    report: dict[str, Any] = {
        "status": "failed" if hard else "passed_with_warnings" if warnings else "passed",
        "hard_failures": hard, "warnings": warnings,
        "rows": len(X), "unique_mints": len(set(mints)),
        "features": len(feature_names), "continuous_target_rows": int(finite.sum()),
        "activity_target_rows": len(activity), "zero_activity_rows": int(np.sum(activity == 0)),
        "target_ranges": {
            "mfe": [float(np.nanmin(mfe)), float(np.nanmax(mfe))],
            "mae": [float(np.nanmin(mae)), float(np.nanmax(mae))],
            "terminal": [float(np.nanmin(terminal)), float(np.nanmax(terminal))],
        },
        "split_audit": missing_by_split,
        "out_of_current_mcap_scope_rows": int(out_of_scope.sum()),
        "market_cap_population": {
            "below_120k": int(np.sum(mcap < 120_000)),
            "current_gate_120k_to_7m": int(np.sum((mcap >= 120_000) & (mcap <= 7_000_000))),
            "above_7m": int(np.sum(mcap > 7_000_000)),
        },
        "baseline_lag_seconds": {
            "rows": int(len(baseline_lags)),
            "median": float(np.median(baseline_lags)),
            "p95": float(np.percentile(baseline_lags, 95)),
            "maximum": float(np.max(baseline_lags)),
            "over_60_seconds": int(np.sum(baseline_lags > 60)),
        },
        "split_date_epochs": split_dates,
        "largest_missingness_drifts": missingness_drift,
        "extreme_return_rows": extreme_detail,
        "checks": [
            "one observation per mint", "four-minute then thirty-minute temporal contract",
            "complete Helius query coverage", "chronological non-overlapping split",
            "no future/target feature names", "path target geometry", "binary activity coverage",
            "feature missingness drift", "market-cap population mismatch", "extreme-return review",
        ],
    }
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if hard:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
