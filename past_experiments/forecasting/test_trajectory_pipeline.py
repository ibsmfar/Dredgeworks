#!/usr/bin/env python3
"""Small invariants for the causal trajectory dataset."""

from __future__ import annotations

import unittest
from datetime import date

from archive_daily import day_bounds
from build_trajectory_dataset import (
    FEATURE_COLUMNS,
    MintWork,
    barrier_outcome,
    rows_for_interval,
)


class TrajectoryPipelineTests(unittest.TestCase):
    def test_barriers_respect_first_hit(self) -> None:
        self.assertEqual(
            barrier_outcome(1.0, [1.1, 1.6, 1.2], [0.95, 0.9, 0.7], 0, 3),
            (1, 0, "up50_first"),
        )
        self.assertEqual(
            barrier_outcome(1.0, [1.1, 1.2, 1.6], [0.95, 0.7, 0.9], 0, 3),
            (0, 1, "down20_first"),
        )
        self.assertEqual(
            barrier_outcome(1.0, [1.6], [0.7], 0, 1),
            (0, 0, "ambiguous_same_bucket"),
        )

    def test_future_price_changes_labels_not_features(self) -> None:
        start = 1_800_000_000
        end = start + 900
        work = MintWork("mint", "pool", start, ((start, end, start + 300),))

        def swaps(with_future_spike: bool) -> list[dict[str, object]]:
            result: list[dict[str, object]] = []
            for offset in range(0, 900, 5):
                price = 1.0
                if with_future_spike and 500 <= offset < 510:
                    price = 1.6
                result.append({
                    "block_time": start + offset,
                    "side": "buy",
                    "quote_amount": 1.0,
                    "execution_price_quote": price,
                    "pool_price_quote": price,
                    "trader": f"wallet-{offset % 4}",
                })
            return result

        original = rows_for_interval(work, work.intervals[0], swaps(False), "policy")
        changed = rows_for_interval(work, work.intervals[0], swaps(True), "policy")
        by_epoch_original = {row[5]: row for row in original}
        by_epoch_changed = {row[5]: row for row in changed}
        epoch = start + 399
        first = by_epoch_original[epoch]
        second = by_epoch_changed[epoch]
        feature_start = 8
        feature_end = feature_start + len(FEATURE_COLUMNS)
        self.assertEqual(first[feature_start:feature_end], second[feature_start:feature_end])
        self.assertNotEqual(first[feature_end:], second[feature_end:])

    def test_day_bounds_respect_dst(self) -> None:
        lower, upper = day_bounds(date(2026, 8, 24), "America/Toronto")
        self.assertEqual(upper - lower, 86_400)


if __name__ == "__main__":
    unittest.main()
