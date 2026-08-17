from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline

from .strategy1 import load_features, matrix


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Walk-forward Strategy 1 validation")
    parser.add_argument("--features", required=True)
    parser.add_argument("--outcomes", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--sol-usd", type=float, default=77.97)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    with Path(args.outcomes).open(newline="", encoding="utf-8") as handle:
        outcome_rows = list(csv.DictReader(handle))
    outcomes = {str(row["mint"]): row for row in outcome_rows}
    features = load_features(Path(args.features), set(outcomes), args.sol_usd)
    ordered = sorted(
        (row for mint, row in features.items() if mint in outcomes),
        key=lambda row: (row["launch_timestamp"], row["launch_slot"]),
    )

    folds = []
    selected: dict[float, list[dict[str, str]]] = {0.01: [], 0.02: [], 0.05: []}
    volume_selected: dict[float, list[dict[str, str]]] = {0.01: [], 0.02: [], 0.05: []}
    for train_fraction in (0.50, 0.60, 0.70, 0.80):
        train_end = int(len(ordered) * train_fraction)
        test_end = int(len(ordered) * (train_fraction + 0.10))
        train = ordered[:train_end]
        test = ordered[train_end:test_end]
        model = make_model()
        model.fit(
            matrix(train),
            np.asarray([outcomes[str(row["mint"])]["result"] == "win" for row in train]),
        )
        probabilities = model.predict_proba(matrix(test))[:, 1]
        labels = np.asarray([outcomes[str(row["mint"])]["result"] == "win" for row in test])
        scored = sorted(
            zip(test, probabilities, strict=True), key=lambda pair: pair[1], reverse=True
        )
        by_volume = sorted(test, key=lambda row: float(row["quote_volume"]), reverse=True)
        fold = {
            "train_fraction": train_fraction,
            "train_n": len(train),
            "test_n": len(test),
            "test_win_rate": float(np.mean(labels)),
            "test_roc_auc": float(roc_auc_score(labels, probabilities)),
            "tiers": [],
        }
        for fraction in selected:
            count = max(1, round(len(test) * fraction))
            model_outcomes = [outcomes[str(row["mint"])] for row, _ in scored[:count]]
            volume_outcomes = [outcomes[str(row["mint"])] for row in by_volume[:count]]
            selected[fraction].extend(model_outcomes)
            volume_selected[fraction].extend(volume_outcomes)
            fold["tiers"].append(
                {
                    "fraction": fraction,
                    "model": summarize(model_outcomes),
                    "volume_only": summarize(volume_outcomes),
                }
            )
        folds.append(fold)

    report = {
        "folds": folds,
        "pooled_out_of_sample": [
            {
                "fraction": fraction,
                "model": summarize(selected[fraction]),
                "volume_only": summarize(volume_selected[fraction]),
            }
            for fraction in selected
        ],
    }
    output = Path(args.output)
    output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2))


def make_model() -> object:
    return make_pipeline(
        SimpleImputer(strategy="median"),
        HistGradientBoostingClassifier(
            learning_rate=0.05,
            max_iter=160,
            max_leaf_nodes=15,
            min_samples_leaf=50,
            l2_regularization=1.0,
            random_state=0,
        ),
    )


def summarize(rows: list[dict[str, str]]) -> dict[str, float | int]:
    if not rows:
        return {"trades": 0}
    returns = [float(row["net_return"]) for row in rows]
    return {
        "trades": len(rows),
        "win_rate": sum(row["result"] == "win" for row in rows) / len(rows),
        "loss_rate": sum(row["result"] == "loss" for row in rows) / len(rows),
        "mean_net_return": sum(returns) / len(returns),
        "positive_net_rate": sum(value > 0 for value in returns) / len(returns),
    }


if __name__ == "__main__":
    main()
