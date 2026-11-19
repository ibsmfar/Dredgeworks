#!/usr/bin/env python3
"""Second pass for four-minute observations that returned zero recorded-pool swaps."""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from backfill_strategy4_candidate_outcomes import CreditBudget, atomic_json, get_api_key, load_dotenv
from build_strategy4_probe_observations import atomic_jsonl
from recover_first_observation_flow import EPISODES, OUTPUT, epoch, fetch_attempt, load_jsonl
from recover_rejected_outcomes_via_dex_pools import RateLimiter, dex_pairs, eligible_pairs


DEFAULT_FIRST_PASS = OUTPUT / "recovered_observation_features.jsonl"
DEFAULT_OUTPUT = OUTPUT / "dex_pool_second_pass"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=Path, default=EPISODES)
    parser.add_argument("--first-pass", type=Path, default=DEFAULT_FIRST_PASS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()
    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")

    episodes = {int(row["candidate"]["id"]): row for row in load_jsonl(args.episodes)}
    first_pass = {
        int(row["candidate_episode_id"]): row for row in load_jsonl(args.first_pass)
    }
    targets = {
        candidate_id: episodes[candidate_id]
        for candidate_id, row in first_pass.items()
        if int(row["decoded_swaps"]) == 0
    }
    args.output.mkdir(parents=True, exist_ok=True)
    limiter = RateLimiter()
    discoveries: dict[int, list[tuple[str, str]]] = {}
    discovery_errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            executor.submit(dex_pairs, row["candidate"]["mint"], limiter): candidate_id
            for candidate_id, row in targets.items()
        }
        for index, future in enumerate(as_completed(futures), 1):
            candidate_id = futures[future]
            episode = targets[candidate_id]
            try:
                discoveries[candidate_id] = eligible_pairs(
                    episode["candidate"]["mint"],
                    epoch(episode["observation"]["end"]),
                    future.result(),
                    first_pass[candidate_id]["pool"],
                )
            except Exception as exc:
                discoveries[candidate_id] = []
                discovery_errors.append({"candidate_episode_id": candidate_id, "error": str(exc)})
            if index % 50 == 0 or index == len(futures):
                status = {
                    "phase": "pool_discovery",
                    "finished": index,
                    "total": len(futures),
                    "with_alternate_pools": sum(bool(value) for value in discoveries.values()),
                    "errors": len(discovery_errors),
                    "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)

    attempts = [
        (candidate_id, pool, quote)
        for candidate_id, pairs in discoveries.items()
        for pool, quote in pairs
    ]
    budget = CreditBudget(None)
    results: dict[int, list[dict[str, Any]]] = {candidate_id: [] for candidate_id in targets}
    fetch_errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(fetch_attempt, targets[candidate_id], pool, quote, api_key, budget):
            (candidate_id, pool)
            for candidate_id, pool, quote in attempts
        }
        for index, future in enumerate(as_completed(futures), 1):
            candidate_id, pool = futures[future]
            try:
                results[candidate_id].append(future.result())
            except Exception as exc:
                fetch_errors.append({"candidate_episode_id": candidate_id, "pool": pool, "error": str(exc)})
            if index % 50 == 0 or index == len(futures):
                status = {
                    "phase": "helius_flow_fetch",
                    "finished": index,
                    "total": len(futures),
                    "recovered_nonzero": sum(
                        any(row["decoded_swaps"] > 0 for row in rows) for rows in results.values()
                    ),
                    "rpc_credits": budget.spent,
                    "errors": len(fetch_errors),
                    "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)

    recovered = []
    merged = dict(first_pass)
    for candidate_id, rows in results.items():
        if not rows:
            continue
        best = max(rows, key=lambda row: (row["decoded_swaps"], row["transactions_examined"]))
        if best["decoded_swaps"] > first_pass[candidate_id]["decoded_swaps"]:
            recovered.append(best)
            merged[candidate_id] = best
    recovered.sort(key=lambda row: row["candidate_episode_id"])
    atomic_jsonl(args.output / "recovered_nonzero_observations.jsonl", recovered)
    atomic_jsonl(
        args.output / "merged_recovered_observation_features.jsonl",
        [merged[candidate_id] for candidate_id in sorted(merged)],
    )
    summary = {
        "status": "complete" if not discovery_errors and not fetch_errors else "partial",
        "zero_swap_targets": len(targets),
        "targets_with_alternate_pools": sum(bool(value) for value in discoveries.values()),
        "pool_attempts": len(attempts),
        "recovered_nonzero": len(recovered),
        "remaining_zero_swap_complete_queries": sum(
            int(row["decoded_swaps"]) == 0 for row in merged.values()
        ),
        "rpc_credits": budget.spent,
        "discovery_errors": discovery_errors,
        "fetch_errors": fetch_errors,
    }
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
