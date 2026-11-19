import sqlite3
import json
import tempfile
import unittest
from pathlib import Path

from rl_trader.historical_plan import (
    Candidate,
    Interval,
    fully_covered,
    group_missing_buckets,
    load_candidate_manifest,
    merge_intervals,
    plan_candidate,
)


class HistoricalPlanTests(unittest.TestCase):
    def test_current_gate_manifest_keeps_only_first_candidate_per_mint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.json"
            path.write_text(json.dumps({"candidates_detail": [
                {
                    "mint": "mint", "pool": "pool", "migrated_epoch": 10,
                    "trigger_epoch": 200, "trigger_market_cap_usd": 130_000,
                    "trigger_buy_share": 0.51,
                },
                {
                    "mint": "mint", "pool": "pool", "migrated_epoch": 10,
                    "trigger_epoch": 100, "trigger_market_cap_usd": 125_000,
                    "trigger_buy_share": 0.49,
                },
            ]}))
            rows = load_candidate_manifest(path, maximum_market_cap_usd=7_000_000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].trigger_epoch, 100)

    def test_merge_intervals_including_touching_ranges(self) -> None:
        self.assertEqual(merge_intervals([(10, 20), (20, 30), (5, 8)]), [
            Interval(5, 8),
            Interval(10, 30),
        ])

    def test_coverage_requires_the_entire_bucket(self) -> None:
        coverage = [Interval(100, 500)]
        self.assertTrue(fully_covered(200, 500, coverage))
        self.assertFalse(fully_covered(200, 501, coverage))

    def test_missing_active_buckets_are_grouped_across_short_empty_gaps(self) -> None:
        buckets = [(0, 10), (300, 20), (900, 30), (3_000, 40)]
        coverage = [Interval(0, 300)]
        self.assertEqual(group_missing_buckets(buckets, coverage), [
            (300, 1_200, 50),
            (3_000, 3_300, 40),
        ])

    def test_zero_transaction_buckets_never_require_a_fetch(self) -> None:
        self.assertEqual(group_missing_buckets([(0, 0), (300, 0)], []), [])

    def test_candidate_planning_only_trusts_named_readable_policies(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            """
            CREATE TABLE enrichment_windows(
                policy_version TEXT, mint TEXT, start_epoch INTEGER,
                end_epoch_exclusive INTEGER
            );
            CREATE TABLE pool_activity_buckets(
                mint TEXT, bucket_seconds INTEGER, bucket_start_epoch INTEGER,
                transaction_count INTEGER,
                PRIMARY KEY(mint,bucket_seconds,bucket_start_epoch)
            );
            INSERT INTO enrichment_windows VALUES('external_only','mint',900,1200);
            INSERT INTO enrichment_windows VALUES('readable_local','mint',1200,1500);
            INSERT INTO pool_activity_buckets VALUES('mint',300,600,5);
            INSERT INTO pool_activity_buckets VALUES('mint',300,900,10);
            INSERT INTO pool_activity_buckets VALUES('mint',300,1200,20);
            """
        )
        candidate = Candidate('mint', 'pool', 0, 1_000, 120_000.0, 0.5, 'seed')
        windows = plan_candidate(
            connection,
            candidate,
            horizon_seconds=500,
            coverage_policies=('readable_local',),
        )
        self.assertEqual([(row.start_epoch, row.end_epoch_exclusive) for row in windows], [
            (900, 1_200),
        ])
        with_context = plan_candidate(
            connection,
            candidate,
            horizon_seconds=500,
            precontext_seconds=300,
            coverage_policies=('readable_local',),
        )
        self.assertEqual(with_context[0].start_epoch, 600)
        exact_gaps = plan_candidate(connection, candidate, horizon_seconds=500,
                                    coverage_policies=('readable_local',), fetch_uncovered_intervals=True)
        self.assertEqual([(row.start_epoch, row.end_epoch_exclusive) for row in exact_gaps], [(1000, 1200)])
        connection.execute("DELETE FROM pool_activity_buckets")
        quiet_gaps = plan_candidate(connection, candidate, horizon_seconds=500,
                                    coverage_policies=('readable_local',), fetch_uncovered_intervals=True)
        self.assertEqual([(row.start_epoch, row.end_epoch_exclusive, row.estimated_transactions)
                          for row in quiet_gaps], [(1000, 1200, 0)])


if __name__ == "__main__":
    unittest.main()
