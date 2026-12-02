#!/usr/bin/env python3
"""Tests for causal multi-horizon trajectory labels."""

from __future__ import annotations

import unittest

from trajectory_targets_v2 import (
    InsufficientFutureCoverage,
    PriceBucket,
    build_horizon_targets,
    build_multi_horizon_targets,
)


START = 1_800_000_000


def buckets_from_closes(closes: list[float]) -> list[PriceBucket]:
    return [
        PriceBucket(START + (index + 1) * 5, close, close, close)
        for index, close in enumerate(closes)
    ]


class TrajectoryTargetsV2Tests(unittest.TestCase):
    def test_multi_horizon_terminal_returns_are_distinct(self) -> None:
        closes = [1.0 + index * 0.01 for index in range(1, 61)]
        targets = build_multi_horizon_targets(START, 1.0, buckets_from_closes(closes))
        self.assertEqual(tuple(targets), (30, 60, 120, 300))
        self.assertLess(targets[30].terminal_return, targets[60].terminal_return)
        self.assertLess(targets[60].terminal_return, targets[300].terminal_return)

    def test_endpoint_return_does_not_hide_adverse_path(self) -> None:
        closes = [0.95, 0.70, 0.75, 0.90, 1.10, 1.25] + [1.25] * 6
        targets = build_horizon_targets(
            START, 1.0, buckets_from_closes(closes), horizon_seconds=60
        )
        self.assertAlmostEqual(targets.terminal_return, 0.25)
        self.assertAlmostEqual(targets.mae, -0.30)
        outcome = next(item for item in targets.barriers if item.pair == "up20_down10")
        self.assertEqual(outcome.outcome, "down_first")

    def test_same_bucket_dual_barrier_is_ambiguous(self) -> None:
        buckets = [PriceBucket(START + 5, 1.60, 0.70, 1.10)]
        buckets.extend(
            PriceBucket(START + epoch, 1.10, 1.10, 1.10)
            for epoch in range(10, 35, 5)
        )
        targets = build_horizon_targets(START, 1.0, buckets, horizon_seconds=30)
        outcome = next(item for item in targets.barriers if item.pair == "up50_down15")
        self.assertEqual(outcome.outcome, "ambiguous_same_bucket")

    def test_incomplete_or_gapped_future_is_rejected(self) -> None:
        buckets = buckets_from_closes([1.0] * 12)
        del buckets[5]
        with self.assertRaises(InsufficientFutureCoverage):
            build_horizon_targets(START, 1.0, buckets, horizon_seconds=60)

    def test_changes_after_horizon_cannot_change_shorter_target(self) -> None:
        original = buckets_from_closes([1.01] * 60)
        changed = list(original)
        changed[20:] = [
            PriceBucket(item.end_epoch, 5.0, 0.1, 3.0) for item in changed[20:]
        ]
        first = build_horizon_targets(START, 1.0, original, horizon_seconds=60)
        second = build_horizon_targets(START, 1.0, changed, horizon_seconds=60)
        self.assertEqual(first, second)

    def test_threshold_events_are_monotonic_for_one_observation(self) -> None:
        targets = build_horizon_targets(
            START, 1.0, buckets_from_closes([1.60] * 12), horizon_seconds=60
        )
        self.assertEqual(targets.terminal_above["p10"], 1)
        self.assertEqual(targets.terminal_above["p20"], 1)
        self.assertEqual(targets.terminal_above["p50"], 1)
        self.assertEqual(targets.terminal_above["p100"], 0)


if __name__ == "__main__":
    unittest.main()
