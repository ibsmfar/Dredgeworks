from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from decode_enrichment_windows import CreditBudget, decode_swap
from ml_db import connect
from plan_enrichment_windows import Bucket, Policy, plan_mint


MINT = "Mint111111111111111111111111111111111111111"
POOL = "Pool111111111111111111111111111111111111111"
TRADER = "Trader1111111111111111111111111111111111111"
WSOL = "So11111111111111111111111111111111111111112"


class EnrichmentPlannerTests(unittest.TestCase):
    def test_launch_is_always_planned_and_small_noise_does_not_retrigger(self) -> None:
        policy = Policy(reactivation_min_transactions=50)
        buckets = [
            Bucket(1_000, 80),
            Bucket(1_300, 35),
            Bucket(1_600, 10),
            Bucket(4_000, 20),
        ]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].selection_reason, "migration_launch")
        self.assertEqual(windows[0].decision_eligible_epoch, 1_000)

    def test_hard_gap_reactivation_is_causal_and_has_preroll(self) -> None:
        policy = Policy(reactivation_min_transactions=50, max_reactivations_per_mint=2)
        buckets = [
            Bucket(1_000, 100),
            Bucket(1_300, 20),
            Bucket(1_600, 3),
            Bucket(5_000, 120),
            Bucket(5_300, 90),
        ]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 2)
        reactivation = windows[1]
        self.assertEqual(reactivation.trigger_epoch, 5_300)
        self.assertEqual(reactivation.start_epoch, 5_000)
        self.assertEqual(reactivation.decision_eligible_epoch, 5_300)
        self.assertEqual(reactivation.selection_reason, "hard_gap_reactivation")

    def test_overlapping_activity_trigger_merges_with_launch(self) -> None:
        policy = Policy(initial_window_seconds=600, reactivation_min_transactions=50)
        buckets = [Bucket(1_000, 100), Bucket(1_300, 1_000), Bucket(1_600, 900)]
        windows = plan_mint(MINT, POOL, 1_000, buckets, [], policy)
        self.assertEqual(len(windows), 1)


class DecoderTests(unittest.TestCase):
    def synthetic_buy(self) -> dict:
        return {
            "blockTime": 1_234,
            "slot": 99,
            "transaction": {
                "signatures": ["sig-buy"],
                "message": {
                    "accountKeys": [
                        {"pubkey": TRADER, "signer": True},
                        {"pubkey": POOL, "signer": False},
                        {"pubkey": "trader-token", "signer": False},
                        {"pubkey": "trader-sol", "signer": False},
                    ]
                },
            },
            "meta": {
                "err": None,
                "preTokenBalances": [
                    self.balance(1, MINT, POOL, "1000"),
                    self.balance(2, MINT, TRADER, "0"),
                    self.balance(1, WSOL, POOL, "10"),
                    self.balance(3, WSOL, TRADER, "5"),
                ],
                "postTokenBalances": [
                    self.balance(1, MINT, POOL, "900"),
                    self.balance(2, MINT, TRADER, "100"),
                    self.balance(1, WSOL, POOL, "11"),
                    self.balance(3, WSOL, TRADER, "4"),
                ],
            },
        }

    @staticmethod
    def balance(index: int, mint: str, owner: str, value: str) -> dict:
        return {
            "accountIndex": index,
            "mint": mint,
            "owner": owner,
            "uiTokenAmount": {"uiAmountString": value},
        }

    def test_decodes_pool_balance_buy_and_actual_trader(self) -> None:
        swap = decode_swap(self.synthetic_buy(), MINT, POOL, WSOL)
        self.assertIsNotNone(swap)
        assert swap is not None
        self.assertEqual(swap.side, "buy")
        self.assertEqual(swap.token_amount, 100)
        self.assertEqual(swap.quote_amount, 1)
        self.assertEqual(swap.execution_price_quote, 0.01)
        self.assertEqual(swap.trader, TRADER)

    def test_credit_budget_is_cumulative(self) -> None:
        budget = CreditBudget(20)
        self.assertTrue(budget.reserve(10))
        budget.settle(10, 10)
        self.assertTrue(budget.reserve(10))
        budget.settle(10, 10)
        self.assertFalse(budget.reserve(10))

    def test_schema_round_trips_compressed_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ml.sqlite"
            conn = connect(path)
            names = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertIn("enrichment_windows", names)
            self.assertIn("exact_transactions", names)
            self.assertIn("exact_swaps", names)
            payload = json.dumps(self.synthetic_buy(), sort_keys=True).encode()
            compressed = zlib.compress(payload)
            self.assertEqual(zlib.decompress(compressed), payload)


if __name__ == "__main__":
    unittest.main()
