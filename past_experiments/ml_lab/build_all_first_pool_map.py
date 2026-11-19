#!/usr/bin/env python3
"""Build one audited pool mapping for every earliest candidate observation."""

from __future__ import annotations

import json
from pathlib import Path

from backfill_strategy4_candidate_outcomes import WSOL
from build_strategy4_probe_observations import atomic_jsonl
from recover_first_observation_flow import EPISODES, OUTCOMES_PLAN, load_jsonl


RECOVERED = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "first_observation_flow_recovery/dex_pool_second_pass/"
    "merged_recovered_observation_features.jsonl"
)
OUTPUT = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "all_first_pool_map.jsonl"
)


def main() -> None:
    first = {}
    for row in load_jsonl(EPISODES):
        candidate = row["candidate"]
        key = (row["observation"]["start"], int(candidate["id"]))
        prior = first.get(candidate["mint"])
        if prior is None or key < prior[0]:
            first[candidate["mint"]] = (key, int(candidate["id"]))
    ids = {candidate_id for _, candidate_id in first.values()}
    plan = json.loads(OUTCOMES_PLAN.read_text())
    mapping = {}
    for window in plan["windows"]:
        for candidate_id in window["candidate_ids"]:
            candidate_id = int(candidate_id)
            if candidate_id in ids:
                mapping[candidate_id] = {
                    "candidate_episode_id": candidate_id,
                    "pool": window["pool"],
                    "quote_mint": window.get("quote_mint") or WSOL,
                    "source": "recorded_pool",
                }
    for row in load_jsonl(RECOVERED):
        candidate_id = int(row["candidate_episode_id"])
        mapping[candidate_id] = {
            "candidate_episode_id": candidate_id,
            "pool": row["pool"], "quote_mint": row.get("quote_mint") or WSOL,
            "source": "recovered_best_observation_pool",
        }
    missing = sorted(ids - set(mapping))
    if missing:
        raise ValueError(f"{len(missing)} first observations lack a pool mapping")
    rows = [mapping[candidate_id] for candidate_id in sorted(mapping)]
    atomic_jsonl(OUTPUT, rows)
    recovered_ids = {int(row["candidate_episode_id"]) for row in load_jsonl(RECOVERED)}
    atomic_jsonl(
        OUTPUT.with_name("original_first_pool_map.jsonl"),
        [row for row in rows if row["candidate_episode_id"] not in recovered_ids],
    )
    print(json.dumps({
        "first_observations": len(ids), "mapped": len(rows),
        "recovered_pool_rows": len(recovered_ids),
        "original_pool_rows": len(rows) - len(recovered_ids),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
