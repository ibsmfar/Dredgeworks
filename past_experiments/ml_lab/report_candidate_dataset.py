#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import math
from collections import Counter, defaultdict
from pathlib import Path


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


def as_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return number


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def pstdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = mean(values)
    return math.sqrt(sum((value - avg) ** 2 for value in values) / len(values))


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def strategy_rows(rows: list[dict[str, str]], strategy: str) -> list[dict[str, str]]:
    if strategy == "all":
        return rows
    prefix = f"strategy{strategy}_"
    return [row for row in rows if row.get("source_db", "").startswith(prefix)]


def feature_rank(rows: list[dict[str, str]], target_column: str) -> list[tuple[float, str, float, float, int, int]]:
    winners = [row for row in rows if row.get(target_column) == "1"]
    losers = [row for row in rows if row.get(target_column) != "1"]
    ranked: list[tuple[float, str, float, float, int, int]] = []
    for column in FEATURE_COLUMNS:
        winner_values = [value for row in winners if (value := as_float(row.get(column))) is not None]
        loser_values = [value for row in losers if (value := as_float(row.get(column))) is not None]
        if len(winner_values) < 10 or len(loser_values) < 10:
            continue
        winner_mean = mean(winner_values)
        loser_mean = mean(loser_values)
        pooled = pstdev(winner_values + loser_values)
        effect = (winner_mean - loser_mean) / pooled if pooled > 0 else 0.0
        ranked.append((abs(effect), column, winner_mean, loser_mean, len(winner_values), len(loser_values)))
    return sorted(ranked, reverse=True)


def bucket_report(rows: list[dict[str, str]], column: str, target: str, buckets: list[float]) -> list[str]:
    usable = [
        (value, row.get(target) == "1")
        for row in rows
        if (value := as_float(row.get(column))) is not None
    ]
    lines: list[str] = []
    previous = -math.inf
    for edge in [*buckets, math.inf]:
        bucket = [hit for value, hit in usable if previous < value <= edge]
        if bucket:
            label = f"({previous:g}, {edge:g}]" if math.isfinite(edge) else f">{previous:g}"
            lines.append(f"{column} {label}: n={len(bucket)} hit={pct(sum(bucket) / len(bucket))}")
        previous = edge
    return lines


def outcome_score(row: dict[str, str], target: str) -> float:
    if row.get(target) == "1":
        value = as_float(row.get("max_return_60s_pct"))
        return value if value is not None else 0.0
    drawdown = as_float(row.get("max_drawdown_60s_pct"))
    return drawdown if drawdown is not None else 0.0


def candidate_thresholds(rows: list[dict[str, str]], column: str) -> list[float]:
    values = sorted({value for row in rows if (value := as_float(row.get(column))) is not None})
    if len(values) < 6:
        return []
    quantiles = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
    return [values[min(len(values) - 1, max(0, int((len(values) - 1) * q)))] for q in quantiles]


def rule_search(rows: list[dict[str, str]], target: str) -> list[tuple[float, str, str, float, int, float, float]]:
    baseline = sum(row.get(target) == "1" for row in rows) / len(rows) if rows else 0.0
    rules: list[tuple[float, str, str, float, int, float, float]] = []
    min_support = max(20, int(len(rows) * 0.04))
    for column in FEATURE_COLUMNS:
        for threshold in candidate_thresholds(rows, column):
            for op in (">=", "<="):
                if op == ">=":
                    selected = [row for row in rows if (value := as_float(row.get(column))) is not None and value >= threshold]
                else:
                    selected = [row for row in rows if (value := as_float(row.get(column))) is not None and value <= threshold]
                if len(selected) < min_support:
                    continue
                hit_rate = sum(row.get(target) == "1" for row in selected) / len(selected)
                avg_score = mean([outcome_score(row, target) for row in selected])
                edge = hit_rate - baseline
                # Prefer high hit-rate improvement, but punish tiny coverage.
                ranking_score = edge * math.sqrt(len(selected))
                rules.append((ranking_score, column, op, threshold, len(selected), hit_rate, avg_score))
    return sorted(rules, reverse=True)


def summarize(rows: list[dict[str, str]], target: str, strategy: str) -> None:
    print(f"rows: {len(rows)}")
    print(f"distinct mints: {len({row['mint'] for row in rows if row.get('mint')})}")
    print(f"strategy: {strategy}")
    print(f"target: {target}")
    print(f"target hit rate: {pct(sum(row.get(target) == '1' for row in rows) / len(rows)) if rows else 'n/a'}")

    by_source = Counter(row.get("source_db", "") for row in rows)
    by_label = Counter(row.get("label_source", "") for row in rows)
    print("sources:", ", ".join(f"{key}={value}" for key, value in by_source.most_common()))
    print("labels:", ", ".join(f"{key}={value}" for key, value in by_label.most_common()))

    for threshold in ["hit_4pct", "hit_8pct", "hit_10pct", "hit_20pct", "hit_50pct"]:
        if threshold in rows[0]:
            print(f"{threshold}: {pct(sum(row.get(threshold) == '1' for row in rows) / len(rows))}")

    print("\nfeature separation, positive minus negative:")
    for effect, column, winner_mean, loser_mean, winner_n, loser_n in feature_rank(rows, target)[:12]:
        print(
            f"{column}: effect={effect:.2f} pos_avg={winner_mean:.4g} "
            f"neg_avg={loser_mean:.4g} n={winner_n}/{loser_n}"
        )

    print("\nquick buckets:")
    for line in bucket_report(rows, "promoted_mcap_usd", target, [150_000, 300_000, 750_000, 2_000_000, 5_000_000, 10_000_000]):
        print(line)
    for line in bucket_report(rows, "promoted_volume_5m_usd", target, [2_500, 5_000, 10_000, 25_000, 50_000, 100_000]):
        print(line)

    print("\nbest one-rule filters:")
    for _, column, op, threshold, support, hit_rate, avg_score in rule_search(rows, target)[:12]:
        print(
            f"{column} {op} {threshold:.4g}: n={support} "
            f"hit={pct(hit_rate)} avg_score={avg_score:.2f}%"
        )


def optional_sklearn(rows: list[dict[str, str]], target: str) -> None:
    try:
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.impute import SimpleImputer
        from sklearn.inspection import permutation_importance
        from sklearn.model_selection import TimeSeriesSplit, cross_val_score
        from sklearn.pipeline import make_pipeline
    except Exception:
        print("\nsklearn not installed; skipped model fit.")
        return

    x: list[list[float | None]] = []
    y: list[int] = []
    for row in rows:
        target_value = row.get(target)
        if target_value not in {"0", "1"}:
            continue
        x.append([as_float(row.get(column)) for column in FEATURE_COLUMNS])
        y.append(int(target_value))
    if len(set(y)) < 2 or len(y) < 100:
        print("\nnot enough labeled class diversity for sklearn model.")
        return

    clf = make_pipeline(
        SimpleImputer(strategy="median"),
        RandomForestClassifier(n_estimators=200, min_samples_leaf=12, random_state=7),
    )
    splits = min(5, max(2, len(y) // 100))
    scores = cross_val_score(clf, x, y, cv=TimeSeriesSplit(n_splits=splits), scoring="roc_auc")
    clf.fit(x, y)
    importance = permutation_importance(clf, x, y, n_repeats=8, random_state=7, scoring="roc_auc")
    ranked = sorted(
        zip(importance.importances_mean, FEATURE_COLUMNS, strict=True),
        reverse=True,
    )
    print(f"\nsklearn random forest walk-forward-ish ROC AUC: {mean(list(scores)):.3f}")
    for score, column in ranked[:10]:
        print(f"{column}: importance={score:.4f}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Report on labeled candidate CSV.")
    parser.add_argument("csv_path", nargs="?", default="ml_lab/out/candidate_labels.csv")
    parser.add_argument("--target", default="hit_4pct")
    parser.add_argument(
        "--strategy",
        choices=["all", "4", "5"],
        default="all",
        help="Evaluate all rows or isolate Strategy 4 / Strategy 5 candidates.",
    )
    args = parser.parse_args()

    rows = load_rows(Path(args.csv_path))
    rows = strategy_rows(rows, args.strategy)
    if not rows:
        raise SystemExit("no rows")
    summarize(rows, args.target, args.strategy)
    optional_sklearn(rows, args.target)


if __name__ == "__main__":
    main()
