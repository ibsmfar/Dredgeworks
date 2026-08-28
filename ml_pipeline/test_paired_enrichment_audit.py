#!/usr/bin/env python3

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prepare_paired_enrichment_audit import (
    Candidate,
    activity_stratum,
    select_cohort,
    write_audit_windows,
)


def candidate(mint: str, transactions: int) -> Candidate:
    return Candidate(
        mint=mint,
        pool=f"pool-{mint}",
        migrated_epoch=1_000,
        first_bucket_epoch=1_000,
        last_bucket_epoch=2_000,
        total_transactions=transactions,
        selective_transactions=max(1, transactions // 2),
        selective_windows=1,
        activity_stratum=activity_stratum(transactions),
    )


class PairedAuditTests(unittest.TestCase):
    def test_activity_strata_boundaries(self) -> None:
        self.assertEqual(activity_stratum(1_000), "tiny_le_1k")
        self.assertEqual(activity_stratum(1_001), "low_1k_10k")
        self.assertEqual(activity_stratum(10_001), "medium_10k_100k")
        self.assertEqual(activity_stratum(100_001), "high_100k_1m")
        self.assertEqual(activity_stratum(1_000_001), "extreme_gt_1m")

    def test_selection_is_deterministic_and_anchors_max_density(self) -> None:
        rows = [
            candidate("tiny-a", 100), candidate("tiny-b", 200),
            candidate("low-a", 2_000), candidate("low-b", 3_000),
            candidate("extreme-a", 1_100_000), candidate("extreme-max", 9_000_000),
        ]
        first = select_cohort(rows, 1, "fixed")
        second = select_cohort(list(reversed(rows)), 1, "fixed")
        self.assertEqual([row.mint for row in first], [row.mint for row in second])
        self.assertIn("extreme-max", {row.mint for row in first})

    def test_full_window_covers_complete_observed_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "audit.sqlite"
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            conn.executescript(
                """
                CREATE TABLE enrichment_windows (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    policy_version TEXT NOT NULL,mint TEXT NOT NULL,pool TEXT NOT NULL,
                    campaign_ordinal INTEGER,trigger_epoch INTEGER NOT NULL,
                    start_epoch INTEGER NOT NULL,end_epoch_exclusive INTEGER NOT NULL,
                    decision_eligible_epoch INTEGER NOT NULL,selection_reason TEXT NOT NULL,
                    estimated_transactions INTEGER NOT NULL,max_transactions INTEGER NOT NULL,
                    priority INTEGER NOT NULL,status TEXT NOT NULL,
                    UNIQUE(policy_version,mint,trigger_epoch)
                );
                CREATE TABLE enrichment_window_scans (
                    window_id INTEGER PRIMARY KEY,status TEXT
                );
                """
            )
            row = candidate("mint-a", 12_345)
            write_audit_windows(conn, "audit-v1", [row])
            stored = conn.execute(
                "SELECT * FROM enrichment_windows WHERE policy_version='audit-v1'"
            ).fetchone()
            self.assertEqual(stored["start_epoch"], row.migrated_epoch)
            self.assertEqual(stored["end_epoch_exclusive"], row.last_bucket_epoch + 300)
            self.assertEqual(stored["max_transactions"], row.total_transactions)
            conn.close()


if __name__ == "__main__":
    unittest.main()
