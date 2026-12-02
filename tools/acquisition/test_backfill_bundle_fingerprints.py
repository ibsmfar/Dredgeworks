#!/usr/bin/env python3

import tempfile
import unittest
from pathlib import Path

from backfill_bundle_fingerprints import FINGERPRINT_VERSION, store
from ml_db import connect


class BackfillBundleFingerprintTests(unittest.TestCase):
    def test_static_fingerprint_never_persists_present_day_remaining_balance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = connect(Path(directory) / "test.sqlite")
            connection.execute(
                "INSERT INTO graduated_mints "
                "(mint,pool,migrated_at_utc,migrated_epoch,source) VALUES (?,?,?,?,?)",
                ("mint", "pool", "1970-01-01T00:01:40Z", 100, "test"),
            )
            value = {
                "mint": "mint",
                "creation_signature": "creation",
                "creation_slot": 10,
                "creation_block_time": 100,
                "total_supply": 1_000.0,
                "bundled_tokens": 400.0,
                "bundled_supply_pct": 40.0,
                "bundled_buyers": 2,
                "bundle_sequence_complete": True,
                "remaining_balances_refreshed": False,
                # These legacy fields are deliberately present and must be ignored.
                "early_cohort_remaining_tokens": 999.0,
                "early_cohort_remaining_supply_pct": 99.9,
                "buys": [
                    {"buyer": "a", "token_account": "ta", "tokens_received": 300.0},
                    {"buyer": "b", "token_account": "tb", "tokens_received": 100.0},
                ],
            }
            with connection:
                store(connection, value)
            row = connection.execute(
                "SELECT * FROM bundle_fingerprints WHERE mint='mint'"
            ).fetchone()
            self.assertEqual(row["fingerprint_version"], FINGERPRINT_VERSION)
            self.assertEqual(row["initial_bundled_supply_pct"], 40.0)
            self.assertNotIn("remaining", row.keys())
            accounts = connection.execute(
                "SELECT SUM(initial_tokens),COUNT(*) FROM bundle_initial_accounts"
            ).fetchone()
            self.assertEqual(tuple(accounts), (400.0, 2))


if __name__ == "__main__":
    unittest.main()
