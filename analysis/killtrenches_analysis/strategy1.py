from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline

from .cluster import cluster_launches
from .db import collection_sessions, connect_read_only
from .features import FEATURE_COLUMNS


@dataclass(frozen=True)
class PricePoint:
    observed_at_ms: int
    price: float
    complete: bool = False


@dataclass(frozen=True)
class PathOutcome:
    entry_price: float
    entry_state_age_seconds: float
    future_updates: int
    result: str
    gross_return: float
    net_return: float
    peak_return: float
    trough_return: float
    final_return: float
    seconds_to_result: float
    completed_curve: bool


def evaluate_path(
    points: list[PricePoint],
    launch_observed_at_ms: int,
    decision_seconds: float,
    latency_seconds: float,
    horizon_seconds: float,
    take_profit: float,
    stop_loss: float,
    cost_rate: float,
) -> PathOutcome | None:
    """Replay a first-touch policy using only states observable along the path."""
    if not points:
        return None
    ordered = sorted(points, key=lambda point: point.observed_at_ms)
    times = [point.observed_at_ms for point in ordered]
    entry_at = launch_observed_at_ms + round((decision_seconds + latency_seconds) * 1000)
    entry_index = bisect_right(times, entry_at) - 1
    if entry_index < 0 or ordered[entry_index].price <= 0:
        return None
    entry = ordered[entry_index]
    if entry.complete:
        return None
    horizon_at = entry_at + round(horizon_seconds * 1000)
    future = [point for point in ordered[entry_index + 1 :] if point.observed_at_ms <= horizon_at]

    result = "timeout"
    gross_return = 0.0
    seconds_to_result = horizon_seconds
    completed = entry.complete
    returns = [0.0]
    for point in future:
        change = point.price / entry.price - 1.0
        returns.append(change)
        completed = completed or point.complete
        elapsed = max(0.0, (point.observed_at_ms - entry_at) / 1000.0)
        if change >= take_profit:
            result = "win"
            gross_return = take_profit
            seconds_to_result = elapsed
            break
        if change <= -stop_loss:
            result = "loss"
            gross_return = -stop_loss
            seconds_to_result = elapsed
            break
    if result == "timeout" and future:
        gross_return = future[-1].price / entry.price - 1.0
    net_return = gross_return - cost_rate
    return PathOutcome(
        entry_price=entry.price,
        entry_state_age_seconds=(entry.observed_at_ms - launch_observed_at_ms) / 1000.0,
        future_updates=len(future),
        result=result,
        gross_return=gross_return,
        net_return=net_return,
        peak_return=max(returns),
        trough_return=min(returns),
        final_return=(future[-1].price / entry.price - 1.0) if future else 0.0,
        seconds_to_result=seconds_to_result,
        completed_curve=completed,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Latency-aware Strategy 1 analysis")
    parser.add_argument("--database", default="data/kill_trenches.sqlite")
    parser.add_argument("--features", required=True)
    parser.add_argument("--artifacts", default="analysis/artifacts")
    parser.add_argument("--decision-seconds", type=float, default=15.0)
    parser.add_argument("--latency-seconds", type=float, default=1.0)
    parser.add_argument("--horizon-seconds", type=float, default=300.0)
    parser.add_argument("--take-profit", type=float, default=0.40)
    parser.add_argument("--stop-loss", type=float, default=0.20)
    parser.add_argument("--cost-rate", type=float, default=0.06)
    parser.add_argument(
        "--sol-usd",
        type=float,
        default=77.97,
        help="Approximate SOL/USD price for normalizing mixed quote-volume features.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    database = Path(args.database).resolve()
    connection = connect_read_only(database)
    sessions = collection_sessions(connection)
    if not sessions:
        raise ValueError("collector database contains no sessions")
    session_start, session_end = sessions[-1]
    launches = connection.execute(
        """
        SELECT l.mint, l.virtual_quote_reserves, l.virtual_token_reserves,
               r.observed_at_ms AS launch_observed_at_ms
        FROM launches l JOIN raw_transactions r USING (signature)
        WHERE r.observed_at_ms BETWEEN ? AND ?
        ORDER BY r.observed_at_ms, l.slot
        """,
        (session_start, session_end),
    ).fetchall()
    launch_by_mint = {str(row["mint"]): row for row in launches}
    points: dict[str, list[PricePoint]] = defaultdict(list)
    for row in launches:
        price = reserve_price(row["virtual_quote_reserves"], row["virtual_token_reserves"])
        if price > 0:
            points[str(row["mint"])].append(PricePoint(int(row["launch_observed_at_ms"]), price))

    for row in connection.execute(
        """
        SELECT t.mint, r.observed_at_ms, t.virtual_quote_reserves,
               t.virtual_token_reserves
        FROM trades t JOIN raw_transactions r USING (signature)
        WHERE r.observed_at_ms BETWEEN ? AND ?
        ORDER BY r.observed_at_ms
        """,
        (session_start, session_end),
    ):
        mint = str(row["mint"])
        if mint not in launch_by_mint:
            continue
        price = reserve_price(row["virtual_quote_reserves"], row["virtual_token_reserves"])
        if price > 0:
            points[mint].append(PricePoint(int(row["observed_at_ms"]), price))

    for row in connection.execute(
        """
        SELECT mint, observed_at_ms, virtual_quote_reserves,
               virtual_token_reserves, complete
        FROM curve_snapshots
        WHERE observed_at_ms BETWEEN ? AND ?
        ORDER BY observed_at_ms
        """,
        (session_start, session_end),
    ):
        mint = str(row["mint"])
        if mint not in launch_by_mint or row["virtual_quote_reserves"] is None:
            continue
        price = reserve_price(row["virtual_quote_reserves"], row["virtual_token_reserves"])
        if price > 0:
            points[mint].append(
                PricePoint(int(row["observed_at_ms"]), price, bool(row["complete"]))
            )
    connection.close()

    features = load_features(Path(args.features), set(launch_by_mint), args.sol_usd)
    canonical: list[dict[str, object]] = []
    grid: list[dict[str, object]] = []
    for mint, launch in launch_by_mint.items():
        launch_ms = int(launch["launch_observed_at_ms"])
        for decision in (3.0, 5.0, 10.0, 15.0):
            for latency in (0.25, 0.5, 1.0, 2.0):
                for take_profit in (0.10, 0.20, 0.40):
                    if (
                        launch_ms + round((decision + latency + args.horizon_seconds) * 1000)
                        > session_end
                    ):
                        continue
                    outcome = evaluate_path(
                        points[mint],
                        launch_ms,
                        decision,
                        latency,
                        args.horizon_seconds,
                        take_profit,
                        args.stop_loss,
                        args.cost_rate,
                    )
                    if outcome is None:
                        continue
                    grid.append(
                        {
                            "decision_seconds": decision,
                            "latency_seconds": latency,
                            "take_profit": take_profit,
                            **summarizable(outcome),
                        }
                    )

        fully_observed = (
            launch_ms
            + round((args.decision_seconds + args.latency_seconds + args.horizon_seconds) * 1000)
            <= session_end
        )
        if not fully_observed:
            continue
        outcome = evaluate_path(
            points[mint],
            launch_ms,
            args.decision_seconds,
            args.latency_seconds,
            args.horizon_seconds,
            args.take_profit,
            args.stop_loss,
            args.cost_rate,
        )
        if outcome is None:
            continue
        canonical.append(
            {
                "mint": mint,
                "launch_observed_at_ms": launch_ms,
                **asdict(outcome),
            }
        )

    canonical.sort(key=lambda row: int(row["launch_observed_at_ms"]))
    feature_rows = [features[str(row["mint"])] for row in canonical if str(row["mint"]) in features]
    outcome_by_mint = {str(row["mint"]): row for row in canonical}
    feature_rows = [row for row in feature_rows if str(row["mint"]) in outcome_by_mint]
    model_report, scored = model_ranking(feature_rows, outcome_by_mint)
    cluster_report = clean_session_clusters(feature_rows, outcome_by_mint)

    generated = datetime.now(timezone.utc)
    output = Path(args.artifacts).resolve() / f"strategy1-{generated.strftime('%Y%m%dT%H%M%SZ')}"
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "latency_outcomes.csv", canonical)
    write_csv(output / "ranked_test_launches.csv", scored)
    write_csv(output / "latency_grid.csv", summarize_grid(grid))
    write_csv(output / "cluster_edge_summary.csv", cluster_report)
    report = {
        "generated_at": generated.isoformat(),
        "database": str(database),
        "latest_session": {
            "start_ms": session_start,
            "end_ms": session_end,
            "duration_hours": (session_end - session_start) / 3_600_000,
            "launches": len(launch_by_mint),
            "fully_observed_canonical": len(canonical),
        },
        "canonical_policy": {
            "decision_seconds": args.decision_seconds,
            "latency_seconds": args.latency_seconds,
            "horizon_seconds": args.horizon_seconds,
            "take_profit": args.take_profit,
            "stop_loss": args.stop_loss,
            "cost_rate": args.cost_rate,
            "sol_usd_for_feature_normalization": args.sol_usd,
        },
        "canonical_all_launches": aggregate(canonical),
        "ranking": model_report,
        "cluster_candidates": cluster_report,
    }
    (output / "strategy1_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps({"artifact_directory": str(output), **report}, indent=2))


def reserve_price(quote: object, token: object) -> float:
    token_value = int(token)
    return int(quote) / token_value if token_value else 0.0


def load_features(path: Path, allowed: set[str], sol_usd: float) -> dict[str, dict[str, object]]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    result: dict[str, dict[str, object]] = {}
    for row in rows:
        mint = str(row["mint"])
        if mint not in allowed:
            continue
        converted: dict[str, object] = dict(row)
        converted["launch_timestamp"] = int(float(str(row["launch_timestamp"])))
        converted["launch_slot"] = int(float(str(row["launch_slot"])))
        for column in FEATURE_COLUMNS:
            converted[column] = float(str(row[column]))
        normalize_quote_features(converted, sol_usd)
        result[mint] = converted
    return result


def normalize_quote_features(row: dict[str, object], sol_usd: float) -> None:
    """Put SOL- and USDC-quoted launch features onto comparable USD-like units."""
    quote_is_usdc = bool(float(row["quote_is_usdc"]))
    multiplier = 1.0 if quote_is_usdc else sol_usd
    for column in (
        "quote_volume",
        "buy_quote_volume",
        "sell_quote_volume",
        "net_quote_flow",
        "volume_per_second",
        "creator_quote_volume",
    ):
        row[column] = float(row[column]) * multiplier

    raw_initial_quote = math.expm1(float(row["log_initial_virtual_quote"]))
    quote_decimals = 6 if quote_is_usdc else 9
    initial_quote_units = raw_initial_quote / 10**quote_decimals
    row["log_initial_virtual_quote"] = math.log1p(initial_quote_units * multiplier)


def summarizable(outcome: PathOutcome) -> dict[str, object]:
    return {
        "result": outcome.result,
        "gross_return": outcome.gross_return,
        "net_return": outcome.net_return,
        "future_updates": outcome.future_updates,
        "completed_curve": int(outcome.completed_curve),
    }


def aggregate(rows: list[dict[str, object]]) -> dict[str, float | int]:
    if not rows:
        return {"trades": 0}
    returns = [float(row["net_return"]) for row in rows]
    gross = [float(row["gross_return"]) for row in rows]
    return {
        "trades": len(rows),
        "win_rate": mean(float(row["result"] == "win") for row in rows),
        "loss_rate": mean(float(row["result"] == "loss") for row in rows),
        "timeout_rate": mean(float(row["result"] == "timeout") for row in rows),
        "mean_gross_return": mean(gross),
        "mean_net_return": mean(returns),
        "median_net_return": statistics.median(returns),
        "positive_net_rate": mean(float(value > 0) for value in returns),
        "completion_rate": mean(float(row["completed_curve"]) for row in rows),
    }


def summarize_grid(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    grouped: dict[tuple[float, float, float], list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        grouped[
            (
                float(row["decision_seconds"]),
                float(row["latency_seconds"]),
                float(row["take_profit"]),
            )
        ].append(row)
    summaries = []
    for (decision, latency, take_profit), group in sorted(grouped.items()):
        summaries.append(
            {
                "decision_seconds": decision,
                "latency_seconds": latency,
                "take_profit": take_profit,
                **aggregate(group),
            }
        )
    return summaries


def model_ranking(
    features: list[dict[str, object]], outcomes: dict[str, dict[str, object]]
) -> tuple[dict[str, object], list[dict[str, object]]]:
    ordered = sorted(features, key=lambda row: (row["launch_timestamp"], row["launch_slot"]))
    split = max(1, min(len(ordered) - 1, int(len(ordered) * 0.7)))
    train, test = ordered[:split], ordered[split:]
    x_train = matrix(train)
    x_test = matrix(test)
    y_train = np.asarray([outcomes[str(row["mint"])]["result"] == "win" for row in train])
    y_test = np.asarray([outcomes[str(row["mint"])]["result"] == "win" for row in test])
    if len(set(y_train)) < 2 or len(set(y_test)) < 2:
        return {"error": "target has only one class in a chronological partition"}, []

    model = make_pipeline(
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
    model.fit(x_train, y_train)
    probabilities = model.predict_proba(x_test)[:, 1]
    volume_index = FEATURE_COLUMNS.index("quote_volume")
    volume_scores = x_test[:, volume_index]
    report: dict[str, object] = {
        "train_launches": len(train),
        "test_launches": len(test),
        "train_win_rate": float(np.mean(y_train)),
        "test_win_rate": float(np.mean(y_test)),
        "test_roc_auc": float(roc_auc_score(y_test, probabilities)),
        "test_average_precision": float(average_precision_score(y_test, probabilities)),
        "volume_only_roc_auc": float(roc_auc_score(y_test, volume_scores)),
        "tiers": [],
    }
    scored = []
    for row, probability in zip(test, probabilities, strict=True):
        outcome = outcomes[str(row["mint"])]
        scored.append(
            {
                "mint": row["mint"],
                "launch_timestamp": row["launch_timestamp"],
                "score": float(probability),
                "quote_volume_15s": row["quote_volume"],
                "unique_wallets_15s": row["unique_wallets"],
                "buy_wallet_hhi_15s": row["buy_wallet_hhi"],
                "repeat_wallet_share_15s": row["repeat_wallet_share"],
                "result": outcome["result"],
                "gross_return": outcome["gross_return"],
                "net_return": outcome["net_return"],
                "peak_return": outcome["peak_return"],
                "trough_return": outcome["trough_return"],
                "completed_curve": outcome["completed_curve"],
            }
        )
    scored.sort(key=lambda row: float(row["score"]), reverse=True)
    tiers = []
    for fraction in (0.01, 0.02, 0.05, 0.10, 0.20):
        count = max(1, round(len(scored) * fraction))
        model_rows = scored[:count]
        volume_rows = sorted(scored, key=lambda row: float(row["quote_volume_15s"]), reverse=True)[
            :count
        ]
        tiers.append(
            {
                "fraction": fraction,
                "model": aggregate(model_rows),
                "volume_only": aggregate(volume_rows),
            }
        )
    report["tiers"] = tiers

    importance = permutation_importance(
        model, x_test, y_test, scoring="roc_auc", n_repeats=3, random_state=0, n_jobs=-1
    )
    ranked_importance = sorted(
        zip(FEATURE_COLUMNS, importance.importances_mean, strict=True),
        key=lambda item: item[1],
        reverse=True,
    )
    report["permutation_importance"] = [
        {"feature": name, "auc_decrease": float(value)} for name, value in ranked_importance[:15]
    ]
    return report, scored


def clean_session_clusters(
    features: list[dict[str, object]], outcomes: dict[str, dict[str, object]]
) -> list[dict[str, object]]:
    assignments, _ = cluster_launches(
        features, train_fraction=0.7, min_cluster_size=30, min_samples=10
    )
    grouped: dict[tuple[int, str], list[dict[str, object]]] = defaultdict(list)
    for assignment in assignments:
        grouped[(int(assignment["cluster"]), str(assignment["split"]))].append(
            outcomes[str(assignment["mint"])]
        )
    candidates = []
    clusters = {cluster for cluster, _ in grouped if cluster >= 0}
    for cluster in sorted(clusters):
        train = grouped.get((cluster, "train"), [])
        test = grouped.get((cluster, "test"), [])
        if len(train) < 20 or len(test) < 20:
            continue
        train_stats = aggregate(train)
        test_stats = aggregate(test)
        candidates.append(
            {
                "cluster": cluster,
                "train_n": len(train),
                "test_n": len(test),
                "train_win_rate": train_stats["win_rate"],
                "test_win_rate": test_stats["win_rate"],
                "train_mean_net_return": train_stats["mean_net_return"],
                "test_mean_net_return": test_stats["mean_net_return"],
                "test_median_net_return": test_stats["median_net_return"],
            }
        )
    return sorted(candidates, key=lambda row: float(row["test_mean_net_return"]), reverse=True)


def matrix(rows: list[dict[str, object]]) -> np.ndarray:
    return np.asarray(
        [[float(row.get(column, math.nan)) for column in FEATURE_COLUMNS] for row in rows],
        dtype=float,
    )


def mean(values: Iterable[float]) -> float:
    materialized = list(values)
    return sum(materialized) / len(materialized) if materialized else math.nan


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
