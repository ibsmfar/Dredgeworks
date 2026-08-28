#!/usr/bin/env python3

import unittest

from backfill_bundle_state import parse_bundle_transaction


def balance(index: int, owner: str, amount: float) -> dict:
    return {
        "accountIndex": index,
        "mint": "mint",
        "owner": owner,
        "uiTokenAmount": {"uiAmountString": str(amount), "decimals": 6},
    }


class BackfillBundleStateTests(unittest.TestCase):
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
