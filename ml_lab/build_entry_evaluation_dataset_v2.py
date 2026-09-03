#!/usr/bin/env python3
"""Build the canonical first-observation Entry Evaluation dataset.

Every mint contributes exactly its earliest Strategy 4 candidate observation.
Recovered Helius four-minute flow replaces incomplete live flow. Continuous
30-minute price targets remain missing only when no defensible baseline/path
exists; a separate factual has-swaps target is available for every row.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path
from typing import Any

import numpy as np

from build_entry_evaluation_training_dataset import (
    SPLIT_NAMES,
    TARGET_NAMES,
    assign_splits,
    atomic_json,
    atomic_jsonl,
    atomic_npz,
    build_features,
    derive_leakage_groups,
    load_jsonl,
    parse_epoch,
)


ROOT = Path("data/entry_evaluation_model_v1")
DEFAULT_EPISODES = ROOT / "historical/all_runs_2_33/episodes/episodes.jsonl"
DEFAULT_BASE_OUTCOMES = ROOT / "historical/all_runs_2_33/outcomes_1m/model_ready_outcomes.jsonl"
DEFAULT_RECOVERY = ROOT / "historical/all_runs_2_33/first_outcome_recovery"
DEFAULT_FLOW = (
    ROOT / "historical/all_runs_2_33/first_observation_flow_recovery/"
    "dex_pool_second_pass/merged_recovered_observation_features.jsonl"
)
DEFAULT_ROBUST_RECOVERED = (
    ROOT / "historical/all_runs_2_33/robust_first_outcome_recovery/outcomes.jsonl"
)
DEFAULT_ROBUST_ORIGINAL = (
    ROOT / "historical/all_runs_2_33/robust_original_first_outcomes/outcomes.jsonl"
)
DEFAULT_OUTPUT = ROOT / "training_v2"
V2_TARGET_NAMES = TARGET_NAMES + ["has_swaps_30m"]


def representative_path_targets(outcome: dict[str, Any]) -> list[float]:
    """Derive price-path targets from one robust price per minute.

    The refetch also stores the highest and lowest individual swap in each
    minute.  Those prints are useful diagnostics, but a single manipulated
    trade must not become the model's claimed maximum upside or drawdown.
    `close_return` is the USD-notional-weighted median price for that minute.
    """
    bars = outcome.get("bars") or []
    if len(bars) != 30 or any(bar is None for bar in bars):
        raise ValueError(
            f"candidate {outcome.get('candidate_episode_id')} lacks 30 representative minute prices"
        )
    # A one-off swap can be wash activity, a decoder outlier, or a price that
    # nobody could realistically execute around.  Confirm a new regime with a
    # causal median of the latest three *traded-minute* representative prices,
    # seeded by the decision price (0 return). Empty minutes carry forward but
    # do not count as independent confirmation.
    # Seed twice so a single future print cannot move the labelled path at all;
    # two separately traded minutes must agree before a new level is accepted.
    traded_history = [0.0, 0.0]
    returns: list[float] = []
    for bar in bars:
        value = float(bar["close_return"])
        if not math.isfinite(value):
            raise ValueError(
                f"candidate {outcome.get('candidate_episode_id')} has a non-finite minute price"
            )
        if int(bar.get("swaps") or 0) > 0:
            traded_history.append(value)
        returns.append(float(statistics.median(traded_history[-3:])))
    peak_minute = max(range(30), key=lambda index: returns[index])
    return [
        max(returns),
        min(returns),
        returns[-1],
        float(peak_minute),
        float(peak_minute * 60),
    ]


def first_episodes(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    selected: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
    for row in rows:
        candidate = row["candidate"]
        key = (parse_epoch(row["observation"]["start"]), int(candidate["id"]))
        prior = selected.get(candidate["mint"])
        if prior is None or key < prior[0]:
            selected[candidate["mint"]] = (key, row)
    return {int(row["candidate"]["id"]): row for _, row in selected.values()}


def load_outcomes(paths: list[Path], first_ids: set[int]) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for path in paths:
        for row in load_jsonl(path):
            candidate_id = int(row["candidate_episode_id"])
            if candidate_id in first_ids:
                result[candidate_id] = row
    return result


def post_observation_activity(
    base_outcomes: dict[int, dict[str, Any]], recovery: Path
) -> dict[int, bool]:
    result = {
        candidate_id: int(row.get("coverage", {}).get("minutes_with_swaps") or 0) > 0
        for candidate_id, row in base_outcomes.items()
    }
    original: dict[int, dict[str, Any]] = {}
    for path in (recovery / "windows").glob("*.json"):
        payload = json.loads(path.read_text())
        row = payload["episodes"][0]
        original[int(row["candidate_episode_id"])] = row
    alternate_path = recovery / "dex_pool_second_pass/recovered_price_paths.jsonl"
    alternate = {
        int(row["candidate_episode_id"]): row
        for row in load_jsonl(alternate_path)
    }
    for candidate_id, row in original.items():
        options = [row]
        if candidate_id in alternate:
            options.append(alternate[candidate_id])
        best = max(
            options,
            key=lambda item: (
                int(item.get("coverage", {}).get("minutes_with_swaps") or 0),
                int(item.get("coverage", {}).get("minutes_with_price") or 0),
            ),
        )
        result[candidate_id] = int(best.get("coverage", {}).get("minutes_with_swaps") or 0) > 0
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=Path, default=DEFAULT_EPISODES)
    parser.add_argument("--base-outcomes", type=Path, default=DEFAULT_BASE_OUTCOMES)
    parser.add_argument("--recovery", type=Path, default=DEFAULT_RECOVERY)
    parser.add_argument("--recovered-flow", type=Path, default=DEFAULT_FLOW)
    parser.add_argument("--robust-recovered", type=Path, default=DEFAULT_ROBUST_RECOVERED)
    parser.add_argument("--robust-original", type=Path, default=DEFAULT_ROBUST_ORIGINAL)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    source_rows = load_jsonl(args.episodes)
    episodes = first_episodes(source_rows)
    first_ids = set(episodes)
    robust_rows = load_jsonl(args.robust_original) + load_jsonl(args.robust_recovered)
    robust_by_id = {int(row["candidate_episode_id"]): row for row in robust_rows}
    if set(robust_by_id) != first_ids:
        raise ValueError(
            f"robust refetch covers {len(robust_by_id)} of {len(first_ids)} first observations"
        )
    flow = {
        candidate_id: {
            "candidate_episode_id": candidate_id,
            "helius_query_complete": row["helius_query_complete"],
            "pool": row["pool"], "quote_mint": row["quote_mint"],
            "exact_flow": row["exact_flow"],
        }
        for candidate_id, row in robust_by_id.items()
    }
    for candidate_id, recovered in flow.items():
        if candidate_id not in episodes:
            raise ValueError(f"recovered flow lacks first source episode: {candidate_id}")
        observation = episodes[candidate_id]["observation"]
        observation["exact_flow"] = recovered["exact_flow"]
        observation["helius_flow_query_complete"] = bool(recovered["helius_query_complete"])
        observation["helius_flow_recovered"] = True
        observation["helius_flow_pool"] = recovered["pool"]

    outcomes = {
        candidate_id: row for candidate_id, row in robust_by_id.items()
        if row.get("model_ready") is True
    }
    activity = {
        candidate_id: int(row.get("coverage", {}).get("meaningful_future_swaps") or 0) > 0
        for candidate_id, row in robust_by_id.items()
    }
    if set(activity) != first_ids:
        missing = sorted(first_ids - set(activity))
        raise ValueError(f"{len(missing)} first observations lack 30-minute query coverage")

    records: list[dict[str, Any]] = []
    feature_rows: list[dict[str, float]] = []
    target_rows: list[list[float]] = []
    for candidate_id, episode in episodes.items():
        candidate = episode["candidate"]
        observation = episode["observation"]
        start_epoch = parse_epoch(observation["start"])
        end_epoch = parse_epoch(observation["end"])
        outcome = outcomes.get(candidate_id)
        outcome_end = end_epoch + 1800
        baseline_epoch = None
        if outcome is not None:
            outcome_end = int(outcome["end_epoch_exclusive"])
            baseline_epoch = outcome.get("baseline", {}).get("epoch")
        record = {
            "candidate_episode_id": candidate_id,
            "run_id": int(candidate["run_id"]),
            "mint": candidate["mint"],
            "symbol": candidate.get("symbol"),
            "observation_start_epoch": start_epoch,
            "observation_end_epoch": end_epoch,
            "outcome_start_epoch": end_epoch,
            "outcome_end_epoch_exclusive": outcome_end,
            "baseline_epoch": int(baseline_epoch) if baseline_epoch is not None else None,
            "regression_target_available": outcome is not None,
            "has_swaps_30m": bool(activity[candidate_id]),
            "flow_source": "helius_robust_refetch",
            "helius_flow_query_complete": bool(
                observation.get("helius_flow_query_complete", candidate_id not in flow)
            ),
        }
        features = build_features(episode)
        features["flow_source_helius_recovered"] = 1.0
        features["flow_query_complete"] = 1.0
        features["market_snapshot_endpoint_available"] = (
            1.0 if observation.get("endpoint_within_60s") else 0.0
        )
        target = (
            representative_path_targets(outcome)
            if outcome is not None
            else [math.nan] * len(TARGET_NAMES)
        )
        target.append(1.0 if activity[candidate_id] else 0.0)
        records.append(record)
        feature_rows.append(features)
        target_rows.append(target)

    derive_leakage_groups(records)
    boundary_dropped = assign_splits(records)
    boundary_ids = {int(row["candidate_episode_id"]) for row in boundary_dropped}
    keep = [index for index, row in enumerate(records) if row["candidate_episode_id"] not in boundary_ids]
    records = [records[index] for index in keep]
    feature_rows = [feature_rows[index] for index in keep]
    target_rows = [target_rows[index] for index in keep]
    ordering = sorted(range(len(records)), key=lambda index: (
        records[index]["observation_start_epoch"], records[index]["candidate_episode_id"]
    ))
    records = [records[index] for index in ordering]
    feature_rows = [feature_rows[index] for index in ordering]
    target_rows = [target_rows[index] for index in ordering]
    feature_names = list(feature_rows[0])
    if any(list(row) != feature_names for row in feature_rows):
        raise ValueError("inconsistent feature schema")
    X = np.asarray([[row[name] for name in feature_names] for row in feature_rows], dtype=np.float32)
    y = np.asarray(target_rows, dtype=np.float32)
    split = np.asarray([int(row["split_code"]) for row in records], dtype=np.int8)
    observation_epoch = np.asarray([row["observation_start_epoch"] for row in records], dtype=np.int64)
    episode_id = np.asarray([row["candidate_episode_id"] for row in records], dtype=np.int64)
    sample_weight = np.ones(len(records), dtype=np.float32)

    args.output.mkdir(parents=True, exist_ok=True)
    atomic_npz(
        args.output / "dataset.npz", X=X, y=y, split_code=split,
        observation_epoch=observation_epoch, candidate_episode_id=episode_id,
        sample_weight=sample_weight,
    )
    atomic_json(args.output / "feature_names.json", feature_names)
    atomic_json(args.output / "target_names.json", V2_TARGET_NAMES)
    atomic_json(args.output / "split_names.json", {str(key): value for key, value in SPLIT_NAMES.items()})
    atomic_jsonl(args.output / "metadata.jsonl", records)
    atomic_jsonl(args.output / "boundary_dropped_observations.jsonl", boundary_dropped)
    regression_available = np.isfinite(y[:, 0])
    summary = {
        "schema_version": "strategy4-entry-evaluation-training-v2",
        "rows": len(records),
        "source_unique_first_mints": len(episodes),
        "boundary_dropped_rows": len(boundary_dropped),
        "recovered_four_minute_flow_rows": len(flow),
        "four_minute_query_coverage_rows": len(records),
        "regression_target_rows": int(regression_available.sum()),
        "activity_target_rows": len(records),
        "no_post_observation_swap_rows": int(np.sum(y[:, -1] == 0)),
        "features": len(feature_names),
        "splits": {
            SPLIT_NAMES[code]: {
                "rows": int(np.sum(split == code)),
                "regression_targets": int(np.sum((split == code) & regression_available)),
                "no_swap": int(np.sum((split == code) & (y[:, -1] == 0))),
            }
            for code in sorted(SPLIT_NAMES)
        },
        "dataset_sha256": hashlib.sha256((args.output / "dataset.npz").read_bytes()).hexdigest(),
        "policy": "one earliest candidate observation per mint; four-minute Helius flow overlay; thirty-minute targets from causal three-traded-minute median confirmation; factual post-observation swap target for all rows",
    }
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
