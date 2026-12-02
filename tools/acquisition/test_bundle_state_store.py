#!/usr/bin/env python3

import tempfile
import unittest
from pathlib import Path

from bundle_state_store import load_tracker, save_snapshot
from ml_db import connect


class BundleStateStoreTests(unittest.TestCase):
    def test_schema_round_trip_and_coverage_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints "
                "(mint,pool,migrated_at_utc,migrated_epoch,source) VALUES (?,?,?,?,?)",
                ("mint", "pool", "1970-01-01T00:01:40Z", 100, "test"),
            )
            connection.execute(
                """INSERT INTO bundle_fingerprints (
                    mint,fingerprint_version,creation_signature,creation_slot,total_supply,
                    initial_bundled_tokens,initial_bundled_supply_pct,
                    initial_largest_cluster_pct,initial_cluster_wallet_count,confidence,
                    bundle_sequence_complete,accounts_truncated
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("mint", "v1", "creation", 1, 1000, 400, 40, 30, 2, 0.8, 1, 0),
            )
            connection.executemany(
                "INSERT INTO bundle_initial_accounts "
                "(mint,owner,token_account,initial_tokens,initial_supply_pct,cohort) "
                "VALUES (?,?,?,?,?,?)",
                (
                    ("mint", "a", "ta", 300, 30, "same_slot_bundle"),
                    ("mint", "b", "tb", 100, 10, "same_slot_bundle"),
                ),
            )
            connection.execute(
                "INSERT INTO bundle_balance_events "
                "(mint,epoch,slot,transaction_index,signature,owner,token_account,post_balance,source) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                ("mint", 120, 2, 0, "sig", "a", "ta", 200, "test"),
            )
            connection.execute(
                "INSERT INTO bundle_state_coverage "
                "(mint,reconstruction_version,complete_through_epoch,owner_discovery_complete," 
                "transfer_history_complete,accounts_truncated,status) VALUES (?,?,?,?,?,?,?)",
                ("mint", "known_owner_lower_bound_v1", 200, 1, 1, 0, "complete"),
            )
            tracker = load_tracker(connection, "mint")
            snapshot = tracker.snapshot(150)
            self.assertTrue(snapshot.available)
            self.assertEqual(snapshot.known_owner_remaining_tokens, 300)
            save_snapshot(connection, "mint", snapshot)
            connection.commit()
            stored = connection.execute(
                "SELECT * FROM bundle_state_snapshots WHERE mint='mint'"
            ).fetchone()
            self.assertEqual(stored["available"], 1)
            self.assertEqual(stored["known_owner_remaining_supply_pct"], 30)


if __name__ == "__main__":
    unittest.main()
