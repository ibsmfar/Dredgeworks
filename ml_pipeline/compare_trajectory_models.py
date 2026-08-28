#!/usr/bin/env python3
"""Compare the transparent baseline and boosted-tree challenger reports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


DEFAULT_LOGISTIC = Path(
    "data/ml_model/models/trajectory_logistic_v3_aug24_usd_baseline/report.json"
)
DEFAULT_LIGHTGBM = Path(
    "data/ml_model/models/trajectory_lightgbm_v3_aug24_usd_challenger/report.json"
)
DEFAULT_OUTPUT = Path("data/ml_model/models/trajectory_v3_aug24_model_comparison")
HORIZONS = (30, 60, 120, 300)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logistic", type=Path, default=DEFAULT_LOGISTIC)
    parser.add_argument("--lightgbm", type=Path, default=DEFAULT_LIGHTGBM)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def metric(report: dict[str, Any], target: str, name: str) -> float:
    return float(report["targets"][target]["test"][name])


def main() -> int:
    args = parse_args()
    logistic = json.loads(args.logistic.read_text())
    lightgbm = json.loads(args.lightgbm.read_text())
    if logistic["dataset_version"] != lightgbm["dataset_version"]:
        raise RuntimeError("reports use different dataset versions")
    if logistic["split"] != lightgbm["split"] or logistic["rows"] != lightgbm["rows"]:
        raise RuntimeError("reports do not use an identical chronological split")

    rows: list[dict[str, Any]] = []
    wins = {"terminal_log_loss": 0, "mfe_auc": 0, "mae_auc": 0}
    for horizon in HORIZONS:
        terminal = f"terminal_distribution_{horizon}s"
        up = f"mfe_at_least_50pct_{horizon}s"
        down = f"mae_at_most_minus20pct_{horizon}s"
        row = {
            "horizon_seconds": horizon,
            "logistic_terminal_log_loss": metric(logistic, terminal, "log_loss"),
            "lightgbm_terminal_log_loss": metric(lightgbm, terminal, "log_loss"),
            "logistic_mfe_auc": metric(logistic, up, "roc_auc"),
            "lightgbm_mfe_auc": metric(lightgbm, up, "roc_auc"),
            "logistic_mae_auc": metric(logistic, down, "roc_auc"),
            "lightgbm_mae_auc": metric(lightgbm, down, "roc_auc"),
        }
        wins["terminal_log_loss"] += int(
            row["lightgbm_terminal_log_loss"] < row["logistic_terminal_log_loss"]
        )
        wins["mfe_auc"] += int(row["lightgbm_mfe_auc"] > row["logistic_mfe_auc"])
        wins["mae_auc"] += int(row["lightgbm_mae_auc"] > row["logistic_mae_auc"])
        for family, report in (("logistic", logistic), ("lightgbm", lightgbm)):
            selected = report["targets"][f"decision_proxy_{horizon}s"]["selected_test_rows"]
            row[f"{family}_selected_terminal_mean"] = float(selected["terminal_return_mean"])
            row[f"{family}_selected_up50_rate"] = float(selected["mfe_at_least_50pct_rate"])
            row[f"{family}_selected_down20_rate"] = float(selected["mae_at_most_minus20pct_rate"])
        rows.append(row)

    preliminary_leader = (
        "lightgbm"
        if sum(wins.values()) >= 8 and wins["terminal_log_loss"] >= 3
        else "inconclusive"
    )
    output = {
        "dataset_version": logistic["dataset_version"],
        "identical_split_verified": True,
        "rows": rows,
        "metric_wins_out_of_four_horizons": wins,
        "single_day_preliminary_leader": preliminary_leader,
        "production_model_selected": False,
        "why_not_production": (
            "August 24 is one market day. It can reveal nonlinear signal, but cannot "
            "establish regime robustness, calibration stability, or live edge."
        ),
        "multi_day_promotion_contract": [
            "Use expanding walk-forward training; never random row splits.",
            "Fit imputation, calibration, feature selection, and model parameters on train/validation only.",
            "Keep the newest multi-day block untouched until all model choices are frozen.",
            "Require LightGBM to improve terminal-distribution log loss and both event rankings across most horizons and folds, not only aggregate rows.",
            "Inspect calibration and opportunity-ranking results campaign-weighted and by market regime.",
            "Reject a challenger with materially worse downside-event calibration or concentrated gains from a few campaigns.",
            "Only after prediction passes: replay a frozen execution policy with fees, slippage, latency, and position constraints.",
            "Measure live inference latency separately before deployment.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.with_suffix(".json").write_text(
        json.dumps(output, indent=2, sort_keys=True) + "\n"
    )
    lines = [
        "# August 24 USD Model Comparison",
        "",
        "Same causal dataset and chronological campaign-purged split for both models.",
        "The decision proxy is a ranking diagnostic, not executable PnL.",
        "",
        "| Horizon | Terminal log loss L/LGBM | +50% MFE AUC L/LGBM | -20% MAE AUC L/LGBM | Selected terminal mean L/LGBM | Selected +50% rate L/LGBM | Selected -20% rate L/LGBM |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row['horizon_seconds']}s "
            f"| {row['logistic_terminal_log_loss']:.4f} / {row['lightgbm_terminal_log_loss']:.4f} "
            f"| {row['logistic_mfe_auc']:.4f} / {row['lightgbm_mfe_auc']:.4f} "
            f"| {row['logistic_mae_auc']:.4f} / {row['lightgbm_mae_auc']:.4f} "
            f"| {row['logistic_selected_terminal_mean']:+.2%} / {row['lightgbm_selected_terminal_mean']:+.2%} "
            f"| {row['logistic_selected_up50_rate']:.2%} / {row['lightgbm_selected_up50_rate']:.2%} "
            f"| {row['logistic_selected_down20_rate']:.2%} / {row['lightgbm_selected_down20_rate']:.2%} |"
        )
    lines.extend((
        "",
        f"Single-day preliminary leader: **{preliminary_leader}**.",
        "",
        "Production selection remains blocked on multi-day expanding walk-forward evaluation and an untouched final holdout.",
    ))
    args.output.with_suffix(".md").write_text("\n".join(lines) + "\n")
    print(json.dumps({
        "status": "complete",
        "json": str(args.output.with_suffix('.json')),
        "markdown": str(args.output.with_suffix('.md')),
        "preliminary_leader": preliminary_leader,
        "wins": wins,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
