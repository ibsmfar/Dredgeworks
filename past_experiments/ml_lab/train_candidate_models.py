#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier, VotingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer


FEATURE_COLUMNS = [
    "promotion_rank",
    "promoted_mcap_usd",
    "promoted_liquidity_usd",
    "promoted_volume_5m_usd",
    "promoted_buy_sell_ratio",
    "promoted_price_change_5m_pct",
    "traders_5m",
    "organic_buyers_5m",
    "net_buyers_5m",
    "buy_organic_volume_5m_usd",
    "sell_organic_volume_5m_usd",
    "volume_change_5m_pct",
    "observations",
    "qualifying_observations",
    "first_eval_delay_s",
    "first_eval_buy_usd",
    "first_eval_sell_usd",
    "first_eval_buy_share",
    "first_eval_largest_buy_share",
    "first_eval_active_buckets",
    "first_eval_history_seconds",
    "first_eval_price_return_pct",
    "first_eval_runup_from_low_pct",
]


@dataclass(frozen=True)
class ModelSpec:
    name: str
    strategy: str
    target: str
    min_rows: int


DEFAULT_SPECS = [
    ModelSpec("s4_hit_100pct", "4", "hit_100pct", 250),
    ModelSpec("s4_hit_50pct", "4", "hit_50pct", 250),
    ModelSpec("s5_hit_20pct", "5", "hit_20pct", 80),
    ModelSpec("s5_hit_10pct", "5", "hit_10pct", 80),
]


def parse_float(value: str | None) -> float:
    if value is None or value == "":
        return math.nan
    try:
        number = float(value)
    except ValueError:
        return math.nan
    return number if math.isfinite(number) else math.nan


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def strategy_rows(rows: list[dict[str, str]], strategy: str, exact_only: bool) -> list[dict[str, str]]:
    prefix = f"strategy{strategy}_"
    selected = [row for row in rows if row.get("source_db", "").startswith(prefix)]
    if exact_only:
        selected = [row for row in selected if row.get("label_source") == "exact_flow"]
    return sorted(selected, key=lambda row: (row.get("decision_at", ""), row.get("run_id", ""), row.get("candidate_id", "")))


def matrix(rows: list[dict[str, str]], target: str) -> tuple[np.ndarray, np.ndarray, list[dict[str, str]]]:
    usable = [row for row in rows if row.get(target) in {"0", "1"}]
    x = np.array([[parse_float(row.get(column)) for column in FEATURE_COLUMNS] for row in usable], dtype=float)
    y = np.array([int(row[target]) for row in usable], dtype=int)
    return x, y, usable


def finite_clip(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=float).copy()
    x[np.isposinf(x)] = math.nan
    x[np.isneginf(x)] = math.nan
    return x


def make_model() -> VotingClassifier:
    # HGB handles missing values well. RF adds variance reduction and feature-shape diversity.
    hgb = Pipeline(
        [
            ("clean", FunctionTransformer(finite_clip, validate=False)),
            (
                "model",
                HistGradientBoostingClassifier(
                    learning_rate=0.045,
                    max_iter=180,
                    max_leaf_nodes=15,
                    l2_regularization=0.25,
                    min_samples_leaf=18,
                    random_state=11,
                ),
            ),
        ]
    )
    rf = Pipeline(
        [
            ("clean", FunctionTransformer(finite_clip, validate=False)),
            (
                "model",
                RandomForestClassifier(
                    n_estimators=300,
                    min_samples_leaf=14,
                    max_features="sqrt",
                    class_weight="balanced_subsample",
                    random_state=17,
                ),
            ),
        ]
    )
    return VotingClassifier(
        estimators=[("hgb", hgb), ("rf", rf)],
        voting="soft",
        weights=[2, 1],
    )


def safe_auc(y_true: np.ndarray, scores: np.ndarray) -> float | None:
    if len(set(y_true.tolist())) < 2:
        return None
    return float(roc_auc_score(y_true, scores))


def safe_ap(y_true: np.ndarray, scores: np.ndarray) -> float | None:
    if len(set(y_true.tolist())) < 2:
        return None
    return float(average_precision_score(y_true, scores))


def score_buckets(y: np.ndarray, scores: np.ndarray) -> list[dict[str, Any]]:
    order = np.argsort(scores)[::-1]
    buckets: list[dict[str, Any]] = []
    for fraction in [0.05, 0.1, 0.2, 0.3]:
        n = max(1, int(len(order) * fraction))
        picked = order[:n]
        buckets.append(
            {
                "top_fraction": fraction,
                "n": int(n),
                "hit_rate": float(y[picked].mean()),
                "avg_score": float(scores[picked].mean()),
            }
        )
    return buckets


def walk_forward_predictions(x: np.ndarray, y: np.ndarray, splits: int) -> tuple[np.ndarray, list[dict[str, Any]]]:
    predictions = np.full(len(y), np.nan)
    fold_reports: list[dict[str, Any]] = []
    splitter = TimeSeriesSplit(n_splits=splits)
    for fold, (train_idx, test_idx) in enumerate(splitter.split(x), start=1):
        model = make_model()
        model.fit(x[train_idx], y[train_idx])
        scores = model.predict_proba(x[test_idx])[:, 1]
        predictions[test_idx] = scores
        fold_reports.append(
            {
                "fold": fold,
                "train_n": int(len(train_idx)),
                "test_n": int(len(test_idx)),
                "base_rate": float(y[test_idx].mean()),
                "roc_auc": safe_auc(y[test_idx], scores),
                "average_precision": safe_ap(y[test_idx], scores),
                "brier": float(brier_score_loss(y[test_idx], scores)),
                "buckets": score_buckets(y[test_idx], scores),
            }
        )
    return predictions, fold_reports


def permutation_importances(model: VotingClassifier, x: np.ndarray, y: np.ndarray) -> list[dict[str, Any]]:
    if len(set(y.tolist())) < 2:
        return []
    result = permutation_importance(
        model,
        x,
        y,
        scoring="average_precision",
        n_repeats=10,
        random_state=23,
    )
    ranked = sorted(
        [
            {
                "feature": FEATURE_COLUMNS[index],
                "importance": float(score),
            }
            for index, score in enumerate(result.importances_mean)
        ],
        key=lambda item: item["importance"],
        reverse=True,
    )
    return ranked


def write_scored_csv(rows: list[dict[str, str]], scores: np.ndarray, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "model_score",
        "source_db",
        "run_id",
        "candidate_id",
        "mint",
        "symbol",
        "promoted_at",
        "decision_at",
        "decision_delay_s",
        "promoted_mcap_usd",
        "promoted_volume_5m_usd",
        "traders_5m",
        "net_buyers_5m",
        "hit_4pct",
        "hit_10pct",
        "hit_20pct",
        "hit_50pct",
        "hit_100pct",
        "max_return_60s_pct",
        "max_return_300s_pct",
        "max_drawdown_60s_pct",
        "max_drawdown_300s_pct",
    ]
    with out_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row, score in sorted(zip(rows, scores, strict=True), key=lambda item: item[1], reverse=True):
            out = {key: row.get(key, "") for key in fieldnames}
            out["model_score"] = f"{score:.8f}" if math.isfinite(float(score)) else ""
            writer.writerow(out)


def train_one(rows: list[dict[str, str]], spec: ModelSpec, out_dir: Path) -> dict[str, Any]:
    selected = strategy_rows(rows, spec.strategy, exact_only=True)
    x, y, usable = matrix(selected, spec.target)
    if len(usable) < spec.min_rows:
        raise ValueError(f"{spec.name}: only {len(usable)} rows; need at least {spec.min_rows}")
    if len(set(y.tolist())) < 2:
        raise ValueError(f"{spec.name}: target has only one class")

    splits = min(5, max(2, len(usable) // 120))
    predictions, fold_reports = walk_forward_predictions(x, y, splits)
    valid = np.isfinite(predictions)
    oos_scores = predictions[valid]
    oos_y = y[valid]

    final_model = make_model()
    final_model.fit(x, y)
    in_sample_scores = final_model.predict_proba(x)[:, 1]

    model_path = out_dir / f"{spec.name}.joblib"
    scored_path = out_dir / f"{spec.name}_scored_candidates.csv"
    joblib.dump(
        {
            "model": final_model,
            "feature_columns": FEATURE_COLUMNS,
            "strategy": spec.strategy,
            "target": spec.target,
        },
        model_path,
    )
    write_scored_csv(usable, in_sample_scores, scored_path)

    return {
        "name": spec.name,
        "strategy": spec.strategy,
        "target": spec.target,
        "rows": int(len(usable)),
        "distinct_mints": int(len({row["mint"] for row in usable})),
        "base_rate": float(y.mean()),
        "oos_rows": int(valid.sum()),
        "oos_roc_auc": safe_auc(oos_y, oos_scores),
        "oos_average_precision": safe_ap(oos_y, oos_scores),
        "oos_brier": float(brier_score_loss(oos_y, oos_scores)),
        "oos_buckets": score_buckets(oos_y, oos_scores),
        "folds": fold_reports,
        "top_features": permutation_importances(final_model, x, y)[:15],
        "model_path": str(model_path),
        "scored_candidates_path": str(scored_path),
    }


def specs_from_args(args: argparse.Namespace) -> list[ModelSpec]:
    if not args.model:
        return DEFAULT_SPECS
    specs: list[ModelSpec] = []
    for value in args.model:
        try:
            name, strategy, target = value.split(":", 2)
        except ValueError as exc:
            raise SystemExit("--model must look like name:strategy:target") from exc
        specs.append(ModelSpec(name, strategy, target, 50))
    return specs


def main() -> None:
    parser = argparse.ArgumentParser(description="Train separate S4/S5 candidate models.")
    parser.add_argument("csv_path", nargs="?", default="ml_lab/out/candidate_labels.csv")
    parser.add_argument("--out-dir", default="ml_lab/out/models")
    parser.add_argument(
        "--model",
        action="append",
        help="Custom model spec name:strategy:target. Example: s5_hit_20pct:5:hit_20pct",
    )
    args = parser.parse_args()

    rows = load_csv(Path(args.csv_path))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    reports = []
    for spec in specs_from_args(args):
        report = train_one(rows, spec, out_dir)
        reports.append(report)
        print(
            f"{spec.name}: rows={report['rows']} base={report['base_rate']:.3f} "
            f"oos_auc={report['oos_roc_auc'] if report['oos_roc_auc'] is not None else 'n/a'} "
            f"oos_ap={report['oos_average_precision'] if report['oos_average_precision'] is not None else 'n/a'}"
        )
        for bucket in report["oos_buckets"]:
            print(
                f"  top {bucket['top_fraction']:.0%}: n={bucket['n']} "
                f"hit={bucket['hit_rate']:.3f} avg_score={bucket['avg_score']:.3f}"
            )
        top = ", ".join(item["feature"] for item in report["top_features"][:5])
        print(f"  top_features: {top}")

    summary_path = out_dir / "model_report.json"
    summary_path.write_text(json.dumps(reports, indent=2))
    print(summary_path)


if __name__ == "__main__":
    main()
