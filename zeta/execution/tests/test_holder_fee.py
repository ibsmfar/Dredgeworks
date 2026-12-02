import copy, json, unittest
from pathlib import Path
from zeta.execution.market import Market, MarketDataError, WSOL

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence/paper_20261005T194909Z"
POOL = "CCrjCmFzfbJL8sDnEjQaKB3dBZKU4rQsqaZKbNNbZhzE"
MINT = "2huzy9hxUBHZ2pPeHA6MzqqKL3HNjc6AbW88YkLopump"


class HolderFeeTests(unittest.TestCase):
    def market(self):
        m = Market()
        m.coins[POOL] = {
            "mint": MINT,
            "pool": POOL,
            "quote": WSOL,
            "eligible": False,
            "first": False,
            "last_order": None,
            "start": 1791229972,
        }
        return m

    def test_captured_sell_vault_and_user_transfers(self):
        tx = json.loads((EVIDENCE / "reserve_mismatch_receipt.json").read_text())
        m = self.market()
        m.consume(tx, tx["slot"], 120.0, tx["blockTime"], tx["transactionIndex"])
        self.assertEqual(m.counts["shared_creator_holder_fee_verified"], 1)
        self.assertEqual(m.counts["reserve_mismatches"], 0)

    def test_unexplained_lamport_still_rejected(self):
        tx = json.loads((EVIDENCE / "reserve_mismatch_receipt.json").read_text())
        for b in tx["meta"]["postTokenBalances"]:
            if b.get("owner") == POOL and b["mint"] == WSOL:
                b["uiTokenAmount"]["amount"] = str(
                    int(b["uiTokenAmount"]["amount"]) + 1
                )
        with self.assertRaises(MarketDataError):
            self.market().consume(
                tx, tx["slot"], 120.0, tx["blockTime"], tx["transactionIndex"]
            )

    def test_all_thirteen_captured_mismatches_have_same_relation(self):
        cases = json.loads((EVIDENCE / "reserve_triage_expanded.json").read_text())[
            "mismatches"
        ]
        self.assertEqual(len(cases), 13)
        for c in cases:
            e = c["event"]
            self.assertIn(e["event"], ("BuyEvent", "SellEvent"))
            self.assertGreater(e["holder_rewards"], 0)
            self.assertEqual(e["holder_rewards"], e["coin_creator_fee"])
            self.assertEqual(
                c["actual"], c["expected"] + c["retained"] - e["holder_rewards"]
            )
