#!/usr/bin/env python3
"""Build the model-ready Strategy 4 Entry Evaluation dataset.

One output row represents one completed four-minute candidate observation.  The
feature matrix contains only information available by the observation end; the
targets describe the following 30 minutes.  No runner/dead/manual class labels
are manufactured here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np


DEFAULT_EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/episodes/episodes.jsonl"
)
DEFAULT_OUTCOMES = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "outcomes_1m/model_ready_outcomes.jsonl"
)
DEFAULT_OUTPUT = Path("data/entry_evaluation_model_v1/training")

BIN_SECONDS = 15
OBSERVATION_SECONDS = 240
BIN_COUNT = OBSERVATION_SECONDS // BIN_SECONDS
TRAIN_CUT_EPOCH = int(datetime(2026, 8, 22, tzinfo=timezone.utc).timestamp())
VALIDATION_CUT_EPOCH = int(datetime(2026, 8, 25, tzinfo=timezone.utc).timestamp())
TARGET_NAMES = [
    "mfe_30m",
    "mae_30m",
    "terminal_return_30m",
    "peak_minute_30m",
    "seconds_to_peak_30m",
]
SPLIT_NAMES = {0: "train", 1: "validation", 2: "test"}

SNAPSHOT_FIELDS = [
    "price_usd",
    "mcap_usd",
    "liquidity_usd",
    "organic_score",
    "is_sus",
    "price_change_5m_pct",
    "volume_change_5m_pct",
    "buy_volume_5m_usd",
    "sell_volume_5m_usd",
    "buy_organic_volume_5m_usd",
    "sell_organic_volume_5m_usd",
    "traders_5m",
    "organic_buyers_5m",
    "net_buyers_5m",
    "qualifying",
]


def finite(value: Any) -> float:
    if value is None:
        return math.nan
    try:
        number = float(value)
    except (TypeError, ValueError):
        return math.nan
    return number if math.isfinite(number) else math.nan


def log1p_nonnegative(value: Any) -> float:
    number = finite(value)
    return math.log1p(max(0.0, number)) if math.isfinite(number) else math.nan


def ratio(numerator: Any, denominator: Any) -> float:
    num, den = finite(numerator), finite(denominator)
    if not math.isfinite(num) or not math.isfinite(den) or den == 0.0:
        return math.nan
    return num / den


def parse_epoch(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open() as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSON") from exc
    return rows


def add(features: dict[str, float], name: str, value: Any) -> None:
    features[name] = finite(value)


def add_candidate_features(features: dict[str, float], candidate: dict[str, Any]) -> None:
    for field in (
        "buy_sell_ratio",
        "price_change_5m_pct",
        "promotion_rank",
        "promotion_window",
    ):
        add(features, f"candidate_{field}", candidate.get(field))
    for field in ("price_usd", "mcap_usd", "liquidity_usd", "volume_5m_usd"):
        add(features, f"candidate_log1p_{field}", log1p_nonnegative(candidate.get(field)))
    add(
        features,
        "candidate_volume_to_mcap",
        ratio(candidate.get("volume_5m_usd"), candidate.get("mcap_usd")),
    )
    add(
        features,
        "candidate_liquidity_to_mcap",
        ratio(candidate.get("liquidity_usd"), candidate.get("mcap_usd")),
    )


def add_exact_flow_features(
    features: dict[str, float], exact: dict[str, Any], candidate_price: Any, candidate_mcap: Any
) -> None:
    for field in (
        "transactions", "all_decoded_transactions", "dust_transactions",
        "buy_count", "sell_count",
    ):
        add(features, f"flow_{field}", exact.get(field))
    for field in ("buy_usd", "sell_usd"):
        add(features, f"flow_log1p_{field}", log1p_nonnegative(exact.get(field)))
    for field in ("net_usd", "buy_share", "largest_transaction_share", "return"):
        add(features, f"flow_{field}", exact.get(field))
    add(features, "flow_active", 1.0 if finite(exact.get("transactions")) > 0 else 0.0)
    add(features, "flow_usd_to_mcap", ratio(
        finite(exact.get("buy_usd")) + finite(exact.get("sell_usd")),
        candidate_mcap,
    ))
    for field in ("open_price_usd", "high_price_usd", "low_price_usd", "close_price_usd"):
        add(features, f"flow_{field}_return_from_candidate", ratio(exact.get(field), candidate_price) - 1.0)

    bins_by_offset = {
        int(row.get("start_offset_seconds", -1)): row for row in exact.get("bins_15s", [])
    }
    for index in range(BIN_COUNT):
        row = bins_by_offset.get(index * BIN_SECONDS, {})
        prefix = f"bin_{index:02d}"
        transactions = finite(row.get("transactions"))
        add(features, f"{prefix}_active", 1.0 if transactions > 0 else 0.0)
        for field in ("transactions", "buy_count", "sell_count"):
            add(features, f"{prefix}_{field}", row.get(field, 0.0))
        for field in ("buy_usd", "sell_usd"):
            add(features, f"{prefix}_log1p_{field}", log1p_nonnegative(row.get(field, 0.0)))
        for field in ("net_usd", "buy_share"):
            add(features, f"{prefix}_{field}", row.get(field))
        for field in ("open_price_usd", "high_price_usd", "low_price_usd", "close_price_usd"):
            price = finite(row.get(field))
            base = finite(candidate_price)
            value = price / base - 1.0 if math.isfinite(price) and math.isfinite(base) and base > 0 else math.nan
            add(features, f"{prefix}_{field}_return", value)
        add(features, f"{prefix}_range_return", ratio(row.get("high_price_usd"), row.get("low_price_usd")) - 1.0)


def linear_slope(values: list[float]) -> float:
    present = [(index, value) for index, value in enumerate(values) if math.isfinite(value)]
    if len(present) < 2:
        return math.nan
    xs = np.asarray([item[0] for item in present], dtype=np.float64)
    ys = np.asarray([item[1] for item in present], dtype=np.float64)
    centered = xs - xs.mean()
    denominator = float(np.dot(centered, centered))
    return float(np.dot(centered, ys - ys.mean()) / denominator) if denominator else 0.0


def add_snapshot_features(
    features: dict[str, float], snapshots: list[dict[str, Any]], candidate_price: Any
) -> None:
    add(features, "snapshots_count", len(snapshots))
    if snapshots:
        epochs = [parse_epoch(str(row["observed_at"])) for row in snapshots]
        add(features, "snapshots_span_seconds", max(epochs) - min(epochs))
    else:
        add(features, "snapshots_span_seconds", 0.0)
    for field in SNAPSHOT_FIELDS:
        values = [finite(row.get(field)) for row in snapshots]
        if field == "price_usd":
            base = finite(candidate_price)
            values = [value / base - 1.0 if math.isfinite(value) and math.isfinite(base) and base > 0 else math.nan for value in values]
        elif field in {
            "mcap_usd", "liquidity_usd", "buy_volume_5m_usd", "sell_volume_5m_usd",
            "buy_organic_volume_5m_usd", "sell_organic_volume_5m_usd",
        }:
            values = [math.log1p(max(0.0, value)) if math.isfinite(value) else math.nan for value in values]
        present = [value for value in values if math.isfinite(value)]
        prefix = f"snapshot_{field}"
        add(features, f"{prefix}_available_fraction", len(present) / len(values) if values else 0.0)
        if not present:
            for suffix in ("first", "last", "delta", "min", "max", "mean", "slope"):
                add(features, f"{prefix}_{suffix}", math.nan)
            continue
        add(features, f"{prefix}_first", present[0])
        add(features, f"{prefix}_last", present[-1])
        add(features, f"{prefix}_delta", present[-1] - present[0])
        add(features, f"{prefix}_min", min(present))
        add(features, f"{prefix}_max", max(present))
        add(features, f"{prefix}_mean", sum(present) / len(present))
        add(features, f"{prefix}_slope", linear_slope(values))


def build_features(episode: dict[str, Any]) -> dict[str, float]:
    features: dict[str, float] = {}
    candidate = episode["candidate"]
    observation = episode["observation"]
    add_candidate_features(features, candidate)
    add_exact_flow_features(
        features, observation.get("exact_flow", {}), candidate.get("price_usd"), candidate.get("mcap_usd")
    )
    add_snapshot_features(features, observation.get("market_snapshots", []), candidate.get("price_usd"))
    add(features, "observation_coin_points", observation.get("coin_observation_points"))
    add(features, "observation_endpoint_shortfall_seconds", observation.get("endpoint_shortfall_seconds"))
    add(features, "observation_endpoint_within_60s", bool(observation.get("endpoint_within_60s")))
    add(features, "observation_maximum_price_gap_seconds", observation.get("maximum_price_gap_seconds"))
    return features


def derive_leakage_groups(rows: list[dict[str, Any]]) -> None:
    """Group only rows whose causal/target windows actually overlap.

    This is deliberately not a market-campaign or price-leg definition.  The
    identifier exists solely to keep overlapping examples in one chronological
    partition.
    """
    by_mint: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_mint[row["mint"]].append(row)
    for mint, mint_rows in by_mint.items():
        mint_rows.sort(key=lambda row: (row["observation_start_epoch"], row["candidate_episode_id"]))
        ordinal = 0
        group_end: int | None = None
        group_start = 0
        for row in mint_rows:
            if group_end is None or row["observation_start_epoch"] >= group_end:
                ordinal += 1
                group_start = row["observation_start_epoch"]
                group_end = row["outcome_end_epoch_exclusive"]
            else:
                group_end = max(group_end, row["outcome_end_epoch_exclusive"])
            leakage_group_id = f"{mint}:{group_start}"
            row["leakage_group_id"] = leakage_group_id
            # Backward-compatible alias consumed by the current trainer.
            row["campaign_id"] = leakage_group_id


def assign_splits(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    campaigns: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        campaigns[row["campaign_id"]].append(row)
    boundary_dropped: list[dict[str, Any]] = []
    for group in campaigns.values():
        campaign_start = min(row["observation_start_epoch"] for row in group)
        campaign_end = max(row["outcome_end_epoch_exclusive"] for row in group)
        if campaign_end <= TRAIN_CUT_EPOCH:
            split_code = 0
        elif campaign_start >= TRAIN_CUT_EPOCH and campaign_end <= VALIDATION_CUT_EPOCH:
            split_code = 1
        elif campaign_start >= VALIDATION_CUT_EPOCH:
            split_code = 2
        else:
            for row in group:
                boundary_dropped.append({**row, "exclusion_reasons": ["campaign_crosses_split_boundary"]})
            continue
        campaign_size = len(group)
        for row in group:
            row["split_code"] = split_code
            row["split"] = SPLIT_NAMES[split_code]
            row["campaign_size"] = campaign_size
            # Every recorded candidate is one requested training example.
            # Group size is split-safety metadata, not a reason to discount it.
            row["sample_weight"] = 1.0
    return boundary_dropped


def quality_reasons(episode: dict[str, Any]) -> list[str]:
    observation = episode["observation"]
    reasons = []
    if finite(observation.get("exact_flow", {}).get("transactions")) <= 0:
        reasons.append("no_exact_flow_transactions")
    if not observation.get("endpoint_within_60s"):
        reasons.append("observation_endpoint_not_within_60s")
    gap = finite(observation.get("maximum_price_gap_seconds"))
    if not math.isfinite(gap) or gap > 60:
        reasons.append("observation_price_gap_over_60s")
    if finite(observation.get("coin_observation_points")) < 2:
        reasons.append("fewer_than_two_coin_observation_points")
    return reasons


def find_overlapping_observations(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag, but retain, separately recorded candidate observations."""
    ordering = sorted(range(len(records)), key=lambda index: (
        records[index]["mint"], records[index]["observation_start_epoch"], records[index]["candidate_episode_id"]
    ))
    flagged: list[dict[str, Any]] = []
    prior_end: dict[str, int] = {}
    for index in ordering:
        row = records[index]
        end = prior_end.get(row["mint"])
        if end is not None and row["observation_start_epoch"] < end:
            flagged.append({
                **row,
                "audit_flags": ["overlaps_prior_four_minute_observation_but_retained"],
            })
        prior_end[row["mint"]] = max(end or 0, row["observation_end_epoch"])
    return flagged


def targets(outcome: dict[str, Any]) -> list[float]:
    metrics = outcome["metrics"]
    peak_minute = finite(metrics.get("peak_minute"))
    return [
        finite(metrics.get("mfe")),
        finite(metrics.get("mae")),
        finite(metrics.get("terminal_return")),
        peak_minute,
        peak_minute * 60.0 if math.isfinite(peak_minute) else math.nan,
    ]


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)


def atomic_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)


def atomic_npz(path: Path, **arrays: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, suffix=".npz")
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        np.savez_compressed(temporary, **arrays)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build(episodes_path: Path, outcomes_path: Path, output: Path) -> dict[str, Any]:
    episode_rows = load_jsonl(episodes_path)
    episodes = {int(row["candidate"]["id"]): row for row in episode_rows}
    outcomes = load_jsonl(outcomes_path)
    first_episode_by_mint: dict[str, dict[str, Any]] = {}
    for episode in episode_rows:
        candidate = episode["candidate"]
        mint = candidate["mint"]
        ordering_key = (
            parse_epoch(episode["observation"]["start"]),
            int(candidate["id"]),
        )
        prior = first_episode_by_mint.get(mint)
        if prior is None or ordering_key < prior["ordering_key"]:
            first_episode_by_mint[mint] = {
                "ordering_key": ordering_key,
                "candidate_episode_id": int(candidate["id"]),
                "run_id": int(candidate["run_id"]),
                "mint": mint,
                "symbol": candidate.get("symbol"),
                "observation_start": episode["observation"]["start"],
            }
    first_episode_ids = {
        row["candidate_episode_id"] for row in first_episode_by_mint.values()
    }
    outcome_ids = {int(row["candidate_episode_id"]) for row in outcomes}
    first_without_model_ready_outcome = [
        {key: value for key, value in row.items() if key != "ordering_key"}
        for row in first_episode_by_mint.values()
        if row["candidate_episode_id"] not in outcome_ids
    ]
    records: list[dict[str, Any]] = []
    feature_rows: list[dict[str, float]] = []
    target_rows: list[list[float]] = []
    missing_episode_ids: list[int] = []
    quality_quarantine: list[dict[str, Any]] = []
    later_observations_excluded: list[dict[str, Any]] = []
    for outcome in outcomes:
        episode_id = int(outcome["candidate_episode_id"])
        episode = episodes.get(episode_id)
        if episode is None:
            missing_episode_ids.append(episode_id)
            continue
        candidate = episode["candidate"]
        if int(candidate["run_id"]) != int(outcome["run_id"]) or candidate["mint"] != outcome["mint"]:
            raise ValueError(f"episode/outcome identity mismatch for candidate {episode_id}")
        start_epoch = parse_epoch(episode["observation"]["start"])
        end_epoch = parse_epoch(episode["observation"]["end"])
        baseline = outcome.get("baseline", {})
        record = {
            "candidate_episode_id": episode_id,
            "run_id": int(outcome["run_id"]),
            "mint": outcome["mint"],
            "symbol": outcome.get("symbol"),
            "observation_start_epoch": start_epoch,
            "observation_end_epoch": end_epoch,
            "outcome_start_epoch": int(outcome["start_epoch"]),
            "outcome_end_epoch_exclusive": int(outcome["end_epoch_exclusive"]),
            "baseline_epoch": int(baseline["epoch"]),
            "baseline_method": baseline.get("method"),
            "source_protocol": outcome.get("source_protocol"),
            "price_quality_status": outcome.get("price_quality", {}).get("status"),
        }
        if episode_id not in first_episode_ids:
            later_observations_excluded.append({
                **record,
                "exclusion_reasons": ["later_observation_for_mint_resurgences_deferred"],
            })
            continue
        reasons = quality_reasons(episode)
        if reasons:
            quality_quarantine.append({**record, "exclusion_reasons": reasons})
            continue
        records.append(record)
        feature_rows.append(build_features(episode))
        target_rows.append(targets(outcome))
    if missing_episode_ids:
        raise ValueError(f"{len(missing_episode_ids)} outcomes lack source episodes")
    if not records:
        raise ValueError("no joined model-ready observations")

    quality_eligible_rows = len(records)
    overlap_flagged = find_overlapping_observations(records)
    derive_leakage_groups(records)
    boundary_dropped = assign_splits(records)
    boundary_ids = {row["candidate_episode_id"] for row in boundary_dropped}
    retained = [index for index, row in enumerate(records) if row["candidate_episode_id"] not in boundary_ids]
    records = [records[index] for index in retained]
    feature_rows = [feature_rows[index] for index in retained]
    target_rows = [target_rows[index] for index in retained]
    ordering = sorted(range(len(records)), key=lambda index: (
        records[index]["observation_start_epoch"], records[index]["candidate_episode_id"]
    ))
    records = [records[index] for index in ordering]
    feature_rows = [feature_rows[index] for index in ordering]
    target_rows = [target_rows[index] for index in ordering]
    feature_names = list(feature_rows[0])
    if any(list(row) != feature_names for row in feature_rows):
        raise ValueError("feature construction produced an inconsistent schema")
    X = np.asarray([[row[name] for name in feature_names] for row in feature_rows], dtype=np.float32)
    y = np.asarray(target_rows, dtype=np.float32)
    if not np.isfinite(y).all():
        raise ValueError("model-ready targets contain missing/non-finite values")

    dataset_hash = hashlib.sha256()
    dataset_hash.update(X.tobytes())
    dataset_hash.update(y.tobytes())
    split_counts = {name: sum(row["split"] == name for row in records) for name in SPLIT_NAMES.values()}
    summary = {
        "schema_version": "strategy4-entry-evaluation-training-v1",
        "rows": len(records),
        "source_model_ready_outcomes": len(outcomes),
        "source_unique_mints": len(first_episode_by_mint),
        "first_observations_with_model_ready_outcome": len(first_episode_ids & outcome_ids),
        "first_observations_without_model_ready_outcome": len(first_without_model_ready_outcome),
        "later_observations_excluded": len(later_observations_excluded),
        "quality_quarantined_rows": len(quality_quarantine),
        "quality_eligible_rows": quality_eligible_rows,
        "overlap_flagged_rows": len(overlap_flagged),
        "overlap_suppressed_rows": 0,
        "boundary_dropped_rows": len(boundary_dropped),
        "features": len(feature_names),
        "targets": TARGET_NAMES,
        "splits": split_counts,
        "leakage_groups": len({row["leakage_group_id"] for row in records}),
        "unique_mints": len({row["mint"] for row in records}),
        "observation_seconds": OBSERVATION_SECONDS,
        "ordered_exact_flow_bins": BIN_COUNT,
        "exact_flow_bin_seconds": BIN_SECONDS,
        "missing_feature_values": int(np.isnan(X).sum()),
        "missing_feature_fraction": float(np.isnan(X).mean()),
        "missingness_policy": "float32 NaN retained; LightGBM handles NaN natively; explicit availability features accompany sparse groups",
        "split_policy": "fixed UTC cuts at 2026-08-22 and 2026-08-25; boundary-spanning campaigns dropped",
        "leakage_group_policy": "same-mint rows join only while their observation/outcome intervals overlap; groups are not market-campaign or price-leg labels",
        "overlap_policy": "no observation is excluded merely for overlap; eligibility is governed by the separate first-observation-per-mint policy",
        "sample_weight_policy": "one recorded candidate equals one training example with weight 1.0",
        "coin_observation_policy": "only the earliest recorded candidate observation for each mint is eligible; all later observations and resurgences are deferred",
        "quality_policy": "requires exact flow, <=60s endpoint and price gaps, and >=2 coin observation points",
        "dataset_sha256": dataset_hash.hexdigest(),
        "source_episodes": str(episodes_path),
        "source_outcomes": str(outcomes_path),
    }
    atomic_npz(
        output / "dataset.npz",
        X=X,
        y=y,
        observation_epoch=np.asarray([row["observation_start_epoch"] for row in records], dtype=np.int64),
        candidate_episode_id=np.asarray([row["candidate_episode_id"] for row in records], dtype=np.int64),
        run_id=np.asarray([row["run_id"] for row in records], dtype=np.int32),
        split_code=np.asarray([row["split_code"] for row in records], dtype=np.int8),
        split_id=np.asarray([row["split_code"] for row in records], dtype=np.int8),
        sample_weight=np.asarray([row["sample_weight"] for row in records], dtype=np.float32),
    )
    atomic_json(output / "feature_names.json", feature_names)
    atomic_json(output / "target_names.json", TARGET_NAMES)
    atomic_json(output / "split_names.json", {str(code): name for code, name in SPLIT_NAMES.items()})
    atomic_jsonl(output / "metadata.jsonl", records)
    atomic_jsonl(output / "quarantined_observations.jsonl", quality_quarantine)
    atomic_jsonl(output / "later_observations_excluded.jsonl", later_observations_excluded)
    atomic_jsonl(
        output / "first_observations_without_model_ready_outcome.jsonl",
        first_without_model_ready_outcome,
    )
    atomic_jsonl(output / "overlapping_observations.jsonl", overlap_flagged)
    # Clear the obsolete artifact so it cannot silently imply rows were removed.
    atomic_jsonl(output / "overlap_suppressed_observations.jsonl", [])
    atomic_jsonl(output / "boundary_dropped_observations.jsonl", boundary_dropped)
    atomic_json(output / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes", type=Path, default=DEFAULT_EPISODES)
    parser.add_argument("--outcomes", type=Path, default=DEFAULT_OUTCOMES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(build(args.episodes, args.outcomes, args.output), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
