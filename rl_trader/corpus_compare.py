"""Compare an isolated rebuild with old shards; never replaces either's shards."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import fields
import json
from pathlib import Path

import numpy as np

from .contracts import Trajectory
from .corpus_queue import atomic_json
from .trajectory import TrajectoryStore


def changed_fields(before: Trajectory, after: Trajectory) -> dict:
    result = {}
    for field in fields(Trajectory):
        left, right = getattr(before, field.name), getattr(after, field.name)
        if isinstance(left, np.ndarray):
            if left.shape != right.shape:
                result[field.name] = {"old_shape": list(left.shape), "new_shape": list(right.shape)}
            elif not np.array_equal(left, right):
                unequal = left != right
                result[field.name] = {
                    "changed_values": int(np.count_nonzero(unequal)),
                    "changed_rows": int(np.count_nonzero(unequal.any(axis=1)))
                    if unequal.ndim > 1 else int(np.count_nonzero(unequal)),
                }
        elif left != right:
            result[field.name] = {"old": left, "new": right}
    return result


def compare(before_store, after_store, before_report: dict, after_report: dict) -> dict:
    old_results = {row["mint"]: row for row in before_report["results"]}
    new_results = {row["mint"]: row for row in after_report["results"]}
    if len(old_results) != len(before_report["results"]) or len(new_results) != len(after_report["results"]):
        raise ValueError("duplicate candidate in comparison report")
    if set(old_results) != set(new_results):
        raise ValueError("comparison requires the same candidate population")
    if before_report.get("candidate_manifest_sha256") != after_report.get("candidate_manifest_sha256"):
        raise ValueError("comparison requires the same candidate manifest")
    if before_report.get("horizon_seconds") != after_report.get("horizon_seconds"):
        raise ValueError("comparison requires the same requested horizon")
    old_by_mint = {}
    new_by_mint = {}
    for store, report, index in (
        (before_store, before_report, old_by_mint),
        (after_store, after_report, new_by_mint),
    ):
        for identifier in report["stored_campaign_ids"]:
            row = store.connection.execute(
                "SELECT mint FROM trajectories WHERE campaign_id=?", (identifier,)
            ).fetchone()
            if row is None or row[0] in index:
                raise ValueError("missing or duplicate first-campaign shard")
            index[row[0]] = identifier
    transitions = Counter()
    changes = {}
    identical = 0
    for mint in sorted(old_results):
        transitions[f"{old_results[mint]['status']} -> {new_results[mint]['status']}"] += 1
        if mint in old_by_mint and mint in new_by_mint:
            difference = changed_fields(before_store.get(old_by_mint[mint]),
                                        after_store.get(new_by_mint[mint]))
            if difference:
                changes[mint] = difference
            else:
                identical += 1
    return {
        "version": "rl-corpus-rebuild-comparison-v1",
        "candidates": len(old_results), "status_transitions": dict(transitions),
        "identical_trajectories": identical, "changed_trajectories": len(changes),
        "removed_terminal_mints": sorted(old_by_mint.keys() - new_by_mint.keys()),
        "added_terminal_mints": sorted(new_by_mint.keys() - old_by_mint.keys()),
        "changes": changes, "training_authorized": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before-store", "after-store", "before-report", "after-report", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    before, after = TrajectoryStore(args.before_store), TrajectoryStore(args.after_store)
    try:
        result = compare(before, after, json.loads(args.before_report.read_text()),
                         json.loads(args.after_report.read_text()))
        result["before_report"] = str(args.before_report)
        result["after_report"] = str(args.after_report)
        atomic_json(args.output, result)
        print(json.dumps({key: value for key, value in result.items()
                          if key not in {"changes", "removed_terminal_mints", "added_terminal_mints"}}))
    finally:
        before.close()
        after.close()


if __name__ == "__main__":
    main()
