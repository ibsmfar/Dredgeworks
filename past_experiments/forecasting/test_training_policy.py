#!/usr/bin/env python3
"""Leakage and weighting invariants for chronological model training."""

from __future__ import annotations

import unittest

from training_policy import (
    GroupSpan,
    TrainingRow,
    aggregate_weight_by_group,
    assign_chronological_groups,
    campaign_balanced_recency_weights,
)


class TrainingPolicyTests(unittest.TestCase):
    def test_groups_and_labels_cannot_cross_split_boundaries(self) -> None:
        groups = [
            GroupSpan("a", "1", 100, 150, 180),
            GroupSpan("b", "1", 190, 210, 230),  # observation starts pre-boundary; purge
            GroupSpan("c", "1", 200, 250, 280),
            GroupSpan("d", "1", 290, 310, 330),  # validation labels cross; purge
            GroupSpan("e", "1", 300, 350, 380),
        ]
        split = assign_chronological_groups(
            groups, train_end_epoch=200, validation_end_epoch=300
        )
        self.assertEqual(split.train, frozenset({("a", "1")}))
        self.assertEqual(split.validation, frozenset({("c", "1")}))
        self.assertEqual(split.test, frozenset({("e", "1")}))
        self.assertEqual(split.purged, frozenset({("b", "1"), ("d", "1")}))
        combined = list(split.train | split.validation | split.test | split.purged)
        self.assertEqual(len(combined), len(set(combined)))

    def test_equal_policy_equalizes_total_campaign_influence(self) -> None:
        rows = [
            TrainingRow("short", "1", 1_000),
            *[TrainingRow("long", "1", 1_000 + index) for index in range(10)],
        ]
        weights = campaign_balanced_recency_weights(
            rows, reference_epoch=2_000, half_life_days=None
        )
        totals = aggregate_weight_by_group(rows, weights)
        self.assertAlmostEqual(totals[("short", "1")], totals[("long", "1")])

    def test_recency_applies_at_campaign_not_row_level(self) -> None:
        reference = 100 * 86_400
        rows = [
            TrainingRow("new", "1", reference),
            TrainingRow("new", "1", reference + 1),
            TrainingRow("old", "1", reference - 60 * 86_400),
            TrainingRow("old", "1", reference - 60 * 86_400 + 1),
        ]
        # Move the reference beyond both rows while preserving exactly 60 days
        # between campaign anchors.
        weights = campaign_balanced_recency_weights(
            rows, reference_epoch=reference + 1, half_life_days=60
        )
        totals = aggregate_weight_by_group(rows, weights)
        self.assertAlmostEqual(
            totals[("old", "1")] / totals[("new", "1")], 0.5, places=5
        )

    def test_future_training_row_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            campaign_balanced_recency_weights(
                [TrainingRow("future", "1", 101)],
                reference_epoch=100,
                half_life_days=60,
            )


if __name__ == "__main__":
    unittest.main()
