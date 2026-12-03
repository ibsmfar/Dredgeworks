from __future__ import annotations

import csv
import math
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

import hdbscan
import numpy as np
from sklearn.decomposition import PCA
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import QuantileTransformer

from .features import FEATURE_COLUMNS


def cluster_launches(
    features: list[dict[str, object]],
    train_fraction: float = 0.7,
    min_cluster_size: int = 30,
    min_samples: int = 10,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Fit on chronological training launches; assign later launches out of sample."""
    if len(features) < max(2 * min_cluster_size, 20):
        raise ValueError("not enough launches for the configured minimum cluster size")
    if not 0.5 <= train_fraction < 1.0:
        raise ValueError("train_fraction must be in [0.5, 1.0)")
    ordered = sorted(features, key=lambda row: (row["launch_timestamp"], row["launch_slot"]))
    split_index = max(min_cluster_size, int(len(ordered) * train_fraction))
    split_index = min(split_index, len(ordered) - 1)
    train = ordered[:split_index]
    test = ordered[split_index:]
    train_matrix = _matrix(train)
    test_matrix = _matrix(test)

    preprocessing = make_pipeline(
        SimpleImputer(strategy="median"),
        QuantileTransformer(
            n_quantiles=min(1000, len(train)),
            output_distribution="normal",
            random_state=0,
        ),
    )
    train_scaled = preprocessing.fit_transform(train_matrix)
    test_scaled = preprocessing.transform(test_matrix)
    representation = PCA(n_components=0.95, random_state=0)
    train_representation = representation.fit_transform(train_scaled)
    test_representation = representation.transform(test_scaled)
    model = hdbscan.HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        prediction_data=True,
        cluster_selection_method="eom",
    )
    train_labels = model.fit_predict(train_representation)
    train_probabilities = model.probabilities_
    if any(label >= 0 for label in train_labels):
        test_labels, test_probabilities = hdbscan.approximate_predict(model, test_representation)
    else:
        test_labels = np.full(len(test), -1, dtype=int)
        test_probabilities = np.zeros(len(test), dtype=float)

    pca = PCA(n_components=2, random_state=0)
    train_embedding = pca.fit_transform(train_scaled)
    test_embedding = pca.transform(test_scaled)
    assignments: list[dict[str, object]] = []
    for split, rows, labels, probabilities, embedding in (
        ("train", train, train_labels, train_probabilities, train_embedding),
        ("test", test, test_labels, test_probabilities, test_embedding),
    ):
        for row, label, probability, coordinates in zip(
            rows, labels, probabilities, embedding, strict=True
        ):
            assignments.append(
                {
                    "mint": row["mint"],
                    "launch_timestamp": row["launch_timestamp"],
                    "split": split,
                    "cluster": int(label),
                    "membership_probability": float(probability),
                    "embedding_x": float(coordinates[0]),
                    "embedding_y": float(coordinates[1]),
                }
            )
    diagnostics = {
        "launches": len(ordered),
        "train_launches": len(train),
        "test_launches": len(test),
        "clusters": len({int(value) for value in train_labels if value >= 0}),
        "train_noise_share": float(np.mean(train_labels < 0)),
        "test_noise_share": float(np.mean(test_labels < 0)),
        "pca_explained_variance": [float(value) for value in pca.explained_variance_ratio_],
        "representation_components": int(representation.n_components_),
        "representation_explained_variance": float(sum(representation.explained_variance_ratio_)),
        "temporal_split_timestamp": int(test[0]["launch_timestamp"]),
    }
    return assignments, diagnostics


def summarize_clusters(
    assignments: list[dict[str, object]], outcomes: list[dict[str, object]]
) -> list[dict[str, object]]:
    outcome_by_mint = {str(row["mint"]): row for row in outcomes}
    grouped: dict[tuple[int, str], list[dict[str, object]]] = defaultdict(list)
    for assignment in assignments:
        outcome = outcome_by_mint.get(str(assignment["mint"]))
        if outcome and int(outcome["fully_observed"]):
            grouped[(int(assignment["cluster"]), str(assignment["split"]))].append(outcome)

    summaries: list[dict[str, object]] = []
    for (cluster, split), rows in sorted(grouped.items()):
        peaks = [float(row["peak_multiple"]) for row in rows]
        summaries.append(
            {
                "cluster": cluster,
                "split": split,
                "fully_observed_launches": len(rows),
                "mean_peak_multiple": _mean(peaks),
                "median_peak_multiple": _median(peaks),
                "hit_1_2x_rate": _mean(float(row["hit_1_2x"]) for row in rows),
                "hit_1_4x_rate": _mean(float(row["hit_1_4x"]) for row in rows),
                "hit_2x_rate": _mean(float(row["hit_2x"]) for row in rows),
                "completion_rate": _mean(float(row["completed_curve"]) for row in rows),
                "median_max_drawdown": _median([float(row["max_drawdown"]) for row in rows]),
                "median_seconds_to_peak": _median([float(row["seconds_to_peak"]) for row in rows]),
            }
        )
    return summaries


def _matrix(rows: list[dict[str, object]]) -> np.ndarray:
    return np.asarray(
        [[float(row.get(column, math.nan)) for column in FEATURE_COLUMNS] for row in rows],
        dtype=float,
    )


def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else math.nan


def _median(values: list[float]) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
