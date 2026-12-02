#!/usr/bin/env python3

import json
import tempfile
import unittest
from pathlib import Path

from backfill_bundle_state import manifest_mints, parse_bundle_transaction
from ml_db import connect


def balance(index: int, owner: str, amount: float) -> dict:
    return {
        "accountIndex": index,
        "mint": "mint",
        "owner": owner,
        "uiTokenAmount": {"uiAmountString": str(amount), "decimals": 6},
    }


class BackfillBundleStateTests(unittest.TestCase):
    def test_manifest_uses_full_candidate_horizon_and_skips_zero_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            connection = connect(root / "test.sqlite")
            for mint in ("positive", "zero"):
                connection.execute(
                    "INSERT INTO graduated_mints "
                    "(mint,pool,migrated_at_utc,migrated_epoch,source) "
                    "VALUES (?,?,?,?,?)",
                    (mint, f"pool-{mint}", "1970-01-01T00:01:40Z", 100, "test"),
                )
                connection.execute(
                    "INSERT INTO bundle_fingerprints "
                    "(mint,fingerprint_version,creation_signature,creation_slot,"
                    "creation_epoch,total_supply,initial_bundled_tokens,"
                    "initial_bundled_supply_pct,initial_largest_cluster_pct,"
                    "initial_cluster_wallet_count,confidence,bundle_sequence_complete,"
                    "accounts_truncated,raw_summary_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        mint, "test", f"create-{mint}", 1, 50, 1_000.0,
                        100.0 if mint == "positive" else 0.0,
                        10.0 if mint == "positive" else 0.0,
                        10.0 if mint == "positive" else 0.0,
                        1 if mint == "positive" else 0, 1.0, 1, 0, "{}",
                    ),
                )
            connection.execute(
                "INSERT INTO bundle_initial_accounts "
                "(mint,owner,token_account,initial_tokens,initial_supply_pct,cohort) "
                "VALUES (?,?,?,?,?,?)",
                ("positive", "owner", "account", 100.0, 10.0, "same_slot_bundle"),
            )
            connection.commit()
            manifest = root / "candidates.json"
            manifest.write_text(json.dumps({"candidates_detail": [
                {"mint": "positive", "migrated_epoch": 100, "trigger_epoch": 500},
                {"mint": "zero", "migrated_epoch": 100, "trigger_epoch": 600},
            ]}))
            self.assertEqual(
                manifest_mints(connection, manifest, 0, 1_000, 3_600, None),
                [("positive", 4_100)],
            )
            connection.execute(
                "INSERT INTO bundle_state_coverage(mint,reconstruction_version,"
                "complete_through_epoch,owner_discovery_complete,"
                "transfer_history_complete,accounts_truncated,status) "
                "VALUES('positive','test',4100,1,1,0,'complete')"
            )
            connection.commit()
            self.assertEqual(
                manifest_mints(connection, manifest, 0, 1_000, 3_600, None),
                [],
            )
            connection.close()

    def test_known_owner_transfer_to_unknown_is_causal_outflow(self) -> None:
        transaction = {
            "blockTime": 100,
            "slot": 10,
            "transactionIndex": 2,
            "transaction": {
                "signatures": ["sig"],
                "message": {"accountKeys": ["known-account", "outside-account"]},
            },
            "meta": {
                "preTokenBalances": [balance(0, "known-owner", 400)],
                "postTokenBalances": [
                    balance(0, "known-owner", 250),
                    balance(1, "outside-owner", 150),
                ],
            },
        }
        parsed = parse_bundle_transaction(transaction, "mint", {"known-owner"})
        self.assertEqual(parsed.balance_events[-1][-1], 250)
        self.assertEqual(sum(row[-1] for row in parsed.outflows), 150)
        self.assertEqual(parsed.discovered_accounts, ("known-account",))

    def test_transfer_between_known_owners_is_not_external_outflow(self) -> None:
        transaction = {
            "blockTime": 100,
            "slot": 10,
            "transactionIndex": 2,
            "transaction": {
                "signatures": ["sig"],
                "message": {"accountKeys": ["a", "b"]},
            },
            "meta": {
                "preTokenBalances": [balance(0, "owner-a", 300), balance(1, "owner-b", 100)],
                "postTokenBalances": [balance(0, "owner-a", 200), balance(1, "owner-b", 200)],
            },
        }
        parsed = parse_bundle_transaction(transaction, "mint", {"owner-a", "owner-b"})
        self.assertEqual(parsed.outflows, ())
        self.assertEqual(set(parsed.discovered_accounts), {"a", "b"})

    def test_closed_known_account_records_zero_balance(self) -> None:
        transaction = {
            "blockTime": 100,
            "slot": 10,
            "transactionIndex": 2,
            "transaction": {
                "signatures": ["sig"],
                "message": {"accountKeys": ["a", "outside"]},
            },
            "meta": {
                "preTokenBalances": [balance(0, "owner-a", 100)],
                "postTokenBalances": [balance(1, "outside-owner", 100)],
            },
        }
        parsed = parse_bundle_transaction(transaction, "mint", {"owner-a"})
        self.assertEqual(parsed.balance_events[0][-1], 0)
        self.assertEqual(parsed.outflows[0][-1], 100)


if __name__ == "__main__":
    unittest.main()
