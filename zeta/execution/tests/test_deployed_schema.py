import base64, copy, json, unittest
from pathlib import Path
from zeta.execution.pump_events import decode_event, transaction_events
from zeta.execution.market import Market, MarketDataError, WSOL
from zeta.execution.features import Features

FIX = Path(__file__).parent / "fixtures"


class DeployedSchemaTests(unittest.TestCase):
    def test_captured_nonzero_tails_and_exact_lengths(self):
        rows = json.loads((FIX / "deployed_swap_events.json").read_text())
        for row, want in zip(rows, [1793789, 441548, 441548]):
            raw = base64.b64decode(row["payload_base64"])
            d = decode_event(raw)
            self.assertEqual(d["pool_creator_fees"], want)
            self.assertNotIn("pool_creator_fees", decode_event(raw[:-8]))
            for malformed in (raw[:-1], raw + bytes(8)):
                with self.assertRaises(ValueError):
                    decode_event(malformed)

    def market(self, tx):
        es = [
            e for e in transaction_events(tx) if e["event"] in ("BuyEvent", "SellEvent")
        ]
        m = Market()
        for e in es:
            pool = e["pool"]
            mint = next(
                b["mint"]
                for b in tx["meta"]["postTokenBalances"]
                if b.get("owner") == pool and b["mint"] != WSOL
            )
            start = e["timestamp"] - 1
            m.coins[pool] = {
                "pool": pool,
                "mint": mint,
                "quote": WSOL,
                "start": start,
                "eligible": True,
                "features": Features(start, 100.0),
                "first": True,
                "last_order": None,
            }
        return m, es

    def test_real_buy_sell_and_v2_physical_reserves(self):
        rows = json.loads((FIX / "deployed_swap_receipts.json").read_text())
        v2 = 0
        for tx in rows:
            m, es = self.market(tx)
            signals = m.consume(
                tx, tx["slot"], 100.0, es[0]["timestamp"], tx["transactionIndex"]
            )
            self.assertTrue(signals)
            self.assertEqual(m.counts["physical_reserves_verified"], len(es))
            v2 += m.counts["retained_fee_reserves_verified"]
        self.assertEqual(v2, 1)

    def test_wrong_vault_balance_disables_coin(self):
        tx = json.loads((FIX / "deployed_swap_receipts.json").read_text())[0]
        m, es = self.market(tx)
        for b in tx["meta"]["postTokenBalances"]:
            if b.get("owner") in m.coins and b["mint"] == WSOL:
                b["uiTokenAmount"]["amount"] = str(
                    int(b["uiTokenAmount"]["amount"]) + 1
                )
        with self.assertRaises(MarketDataError):
            m.consume(tx, tx["slot"], 100.0, es[0]["timestamp"], tx["transactionIndex"])
        self.assertEqual(m.counts["reserve_mismatches"], 1)
