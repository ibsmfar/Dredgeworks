from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cluster_campaigns import Bucket, ClusterConfig, cluster_buckets


def buckets(counts: list[int], start: int = 0, step: int = 300) -> list[Bucket]:
    return [Bucket(start + index * step, count, count, 0) for index, count in enumerate(counts)]


class CampaignClusteringTests(unittest.TestCase):
    def test_continuous_campaign_remains_one(self) -> None:
        result = cluster_buckets(buckets([10, 25, 50, 30, 12]), ClusterConfig())
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].transaction_count, 127)

    def test_hard_gap_splits_campaigns(self) -> None:
        rows = buckets([20, 30]) + buckets([40, 50], start=2400)
        result = cluster_buckets(rows, ClusterConfig())
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1].split_reason, "hard_inactivity_gap")

    def test_background_trickle_then_acceleration_splits(self) -> None:
        result = cluster_buckets(buckets([80, 100, 4, 2, 3, 60, 90]), ClusterConfig())
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1].split_reason, "valley_reactivation")
        self.assertEqual(result[1].transaction_count, 150)

    def test_small_rebound_does_not_create_false_campaign(self) -> None:
        result = cluster_buckets(buckets([80, 100, 4, 2, 3, 8, 7]), ClusterConfig())
        self.assertEqual(len(result), 1)


if __name__ == "__main__":
    unittest.main()
