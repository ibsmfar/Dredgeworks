import tempfile
import unittest
from pathlib import Path

from ml_db import connect
from rl_trader.contracts import SwapEvent
from rl_trader.historical_discover import discover_day
from rl_trader.historical_materialize import CandidateSeed, OrderedSwap


class HistoricalDiscoveryTests(unittest.TestCase):
    def test_best_effort_bundle_estimate_does_not_exclude_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints(mint,pool,migrated_at_utc,migrated_epoch,source) "
                "VALUES('mint','pool','1970-01-01T00:00:00Z',100,'test')"
            )
            connection.execute(
                "INSERT INTO bundle_fingerprints(mint,fingerprint_version,creation_signature,"
                "creation_slot,creation_epoch,total_supply,initial_bundled_tokens,"
                "initial_bundled_supply_pct,initial_largest_cluster_pct,"
                "initial_cluster_wallet_count,confidence,bundle_sequence_complete,"
                "accounts_truncated,raw_summary_json) "
                "VALUES('mint','test','sig',1,1,1000000000,500000000,50,50,5,0,0,0,'{}')"
            )
            connection.execute(
                "INSERT INTO enrichment_windows(policy_version,mint,pool,trigger_epoch,"
                "start_epoch,end_epoch_exclusive,decision_eligible_epoch,selection_reason,"
                "estimated_transactions,max_transactions,priority) "
                "VALUES('information','mint','pool',0,0,1000,0,'test',10,10,1)"
            )
            connection.execute("INSERT INTO enrichment_window_scans(window_id,status) VALUES(1,'complete')")
            connection.commit()
            rows = []
            for index in range(10):
                event = SwapEvent(
                    (100 + index) * 1_000, f"sig-{index}", index, "mint", "pool",
                    "buy", 1_000.0, 1_000.0, 0.0002, f"wallet-{index}",
                    500_000_000.0, 50_000.0,
                )
                rows.append(OrderedSwap(event, index, 500_000_000.0, 50_000.0))
            candidates, _results = discover_day(
                connection,
                [CandidateSeed("mint", "pool", 100, 100)],
                {"mint": rows},
                ("information",),
            )
            connection.close()
            self.assertEqual(len(candidates), 1)
            self.assertFalse(candidates[0]["bundle_sequence_complete"])

    def test_discovery_emits_only_a_proven_current_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints(mint,pool,migrated_at_utc,migrated_epoch,source) "
                "VALUES('mint','pool','1970-01-01T00:00:00Z',100,'test')"
            )
            connection.execute(
                "INSERT INTO bundle_fingerprints(mint,fingerprint_version,creation_signature,"
                "creation_slot,creation_epoch,total_supply,initial_bundled_tokens,"
                "initial_bundled_supply_pct,initial_largest_cluster_pct,"
                "initial_cluster_wallet_count,confidence,bundle_sequence_complete,"
                "accounts_truncated,raw_summary_json) "
                "VALUES('mint','test','sig',1,1,1000000000,0,0,0,0,1,1,0,'{}')"
            )
            connection.execute(
                "INSERT INTO enrichment_windows(policy_version,mint,pool,trigger_epoch,"
                "start_epoch,end_epoch_exclusive,decision_eligible_epoch,selection_reason,"
                "estimated_transactions,max_transactions,priority) "
                "VALUES('information','mint','pool',0,0,1000,0,'test',10,10,1)"
            )
            connection.execute("INSERT INTO enrichment_window_scans(window_id,status) VALUES(1,'complete')")
            connection.commit()
            rows = []
            for index in range(10):
                event = SwapEvent(
                    (100 + index) * 1_000, f"sig-{index}", index, "mint", "pool",
                    "buy", 1_000.0, 1_000.0, 0.0002, f"wallet-{index}",
                    500_000_000.0, 50_000.0,
                )
                rows.append(OrderedSwap(event, index, 500_000_000.0, 50_000.0))
            candidates, results = discover_day(
                connection,
                [CandidateSeed("mint", "pool", 100, 100)],
                {"mint": rows},
                ("information",),
            )
            connection.close()
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["trigger_epoch"], 109)
            self.assertEqual(results[0]["status"], "candidate")


if __name__ == "__main__":
    unittest.main()
