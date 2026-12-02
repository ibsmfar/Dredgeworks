"""Synthetic confirmed receipts exercise production runtime; no network or signer."""

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from zeta.execution.config import Settings, PILOT_LIMITS
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.runtime import Runtime
from zeta.execution.broker import actual_fill


def receipt(side, before_tokens, tokens, quote, setup=0, failed=False):
    after_tokens = before_tokens + (tokens if side == "buy" else -tokens)
    fee = 10000
    delta = (-quote - fee - setup) if side == "buy" else quote - fee - setup
    if failed:
        delta = -fee
        after_tokens = before_tokens
        setup = 0

    def token(n):
        return (
            [{"owner": "wallet", "mint": "mint", "uiTokenAmount": {"amount": str(n)}}]
            if n
            else []
        )

    return {
        "version": 0,
        "blockTime": int(time.time()),
        "transaction": {
            "message": {"accountKeys": ["wallet", "deposit"], "instructions": []}
        },
        "meta": {
            "err": {"InstructionError": [0, "failed"]} if failed else None,
            "fee": fee,
            "preBalances": [251503319, 0 if setup else 1513840],
            "postBalances": [251503319 + delta, setup if setup else 1513840],
            "preTokenBalances": token(before_tokens),
            "postTokenBalances": token(after_tokens),
        },
    }


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_separate_exits_unknown_receipt_restart_and_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.sqlite"
            ledger = Ledger(path)
            settings = Settings(**PILOT_LIMITS)
            e = Engine(ledger, settings)
            e.initialize(251503319, "wallet", "paper")
            e.entries_enabled = True

            class Broker:
                def __init__(self):
                    self.inventory = 0
                    self.n = 0
                    self.pending = {}
                    self.fail_exit = True

                async def build(self, p, side):
                    self.n += 1
                    sig = "synthetic-" + str(self.n)
                    tokens = 5000 if side == "buy" else p["tokens"]
                    quote = 5000000 if side == "buy" else 6000000
                    failed = side == "sell" and self.fail_exit
                    if failed:
                        self.fail_exit = False
                    setup = 1513840 if side == "buy" and self.inventory == 0 else 0
                    self.pending[sig] = receipt(
                        side, self.inventory, tokens, quote, setup, failed
                    )
                    if not failed:
                        self.inventory += tokens if side == "buy" else -tokens
                    return {
                        "signature": sig,
                        "wire": "synthetic",
                        "last_valid_height": 100,
                        "quote": {
                            "expected_output": tokens if side == "buy" else quote
                        },
                    }

                async def submit(self, wire):
                    raise TimeoutError("synthetic lost response")

                async def resolve(self, a):
                    return "transaction", self.pending[a["signature"]]

            b = Broker()
            r = Runtime(e, None, b, None, None, paper=False)
            r.fx = 100.0
            try:
                ids = []
                for i in range(2):
                    id = e.reserve_buy(str(i), "mint", 100.0, 1000.0, time.time())
                    ids.append(id)
                    e.state["positions"][id]["pool"] = "pool"
                    await r.trade(id, "buy")
                self.assertEqual(b.inventory, 10000)
                self.assertEqual(e.state["setup_locked"], 1513840)
                # Durable unresolved exit crosses a process restart before receipt reconciliation.
                first = e.state["positions"][ids[0]]
                e.exits(first["entry_at"] + 300, {})
                built = await b.build(first, "sell")
                e.prepared(
                    ids[0], "sell", built["signature"], "synthetic", 100, built["quote"]
                )
                e.unknown(built["signature"])
                ledger.close()
                ledger = Ledger(path)
                e = Engine(ledger, settings)
                r = Runtime(e, None, b, None, None, paper=False)
                r.fx = 100.0
                await r.reconcile_one(built["signature"])
                self.assertEqual(e.state["positions"][ids[0]]["state"], "EXIT_REQUIRED")
                self.assertEqual(e.state["positions"][ids[0]]["tokens"], 5000)
                await r.trade(ids[0], "sell")
                self.assertEqual(e.state["positions"][ids[0]]["state"], "CLOSED")
                self.assertEqual(e.state["positions"][ids[1]]["tokens"], 5000)
                e.exits(e.state["positions"][ids[1]]["entry_at"] + 300, {})
                await r.trade(ids[1], "sell")
                self.assertEqual(b.inventory, 0)
                self.assertEqual(e.state["fees_spent"], 50000)
                self.assertEqual(e.state["gross_pnl_lamports"], 2000000)
                self.assertEqual(e.state["setup_locked"], 1513840)
                self.assertEqual(e.state["protected_lamports"], 125751660)
                before = e.summary()
                await r.reconcile_one(
                    e.state["positions"][ids[0]].get("attempt") or "synthetic-4"
                )
                self.assertEqual(e.summary(), before)
                e.check()
            finally:
                ledger.close()

    async def test_paper_costs_charge_deposit_once_per_mint(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.sqlite")
            try:
                e = Engine(ledger, Settings(**PILOT_LIMITS))
                e.initialize(251503319, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, None, None, None, None, paper=True, paper_costs=True)
                r.fx = 100.0
                r.market.marks["mint"] = (1000.0, time.time())
                for i in range(2):
                    id = e.reserve_buy(str(i), "mint", 100.0, 1000.0, time.time())
                    await r.trade(id, "buy")
                self.assertEqual(e.state["setup_locked"], 5000000)
                self.assertEqual(e.state["fees_spent"], 20000)
                e.check()
            finally:
                ledger.close()


class AccountingTests(unittest.TestCase):
    def test_sell_only_debits_its_lot_from_shared_inventory(self):
        f = actual_fill(receipt("sell", 10000, 4000, 4200000), "wallet", "mint", "sell")
        self.assertEqual(
            (f["tokens"], f["quote_lamports"], f["setup"]), (4000, 4200000, 0)
        )

    def test_refund_is_not_misreported_as_profit(self):
        tx = receipt("sell", 4000, 4000, 4200000)
        tx["meta"]["postBalances"][1] = 0
        with self.assertRaisesRegex(ValueError, "refund"):
            actual_fill(tx, "wallet", "mint", "sell")

    def test_no_speculative_setup_blocks_ten_positions(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.sqlite")
            try:
                e = Engine(ledger, Settings(**PILOT_LIMITS))
                e.initialize(251503319, "wallet", "paper")
                e.entries_enabled = True
                ids = [
                    e.reserve_buy(str(i), "mint", 100.0, 1000.0, time.time())
                    for i in range(11)
                ]
                self.assertEqual(sum(x is not None for x in ids), 10)
                self.assertEqual(e.state["fees_reserved"], 200000)
                self.assertEqual(e.state["skips"], {"capacity": 1})
                self.assertTrue(e.reserve_costs(ids[0], 2860040))
                self.assertEqual(e.state["fees_reserved"], 3060040)
                self.assertEqual(e.state["positions"][ids[1]]["fee_reserve"], 20000)
                e.check()
            finally:
                ledger.close()

    def test_measured_setup_cannot_exceed_fixed_fee_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.sqlite")
            try:
                e = Engine(ledger, Settings(**PILOT_LIMITS))
                e.initialize(251503319, "wallet", "paper")
                e.entries_enabled = True
                id = e.reserve_buy("a", "mint", 100.0, 1000.0, time.time())
                before = e.summary()
                self.assertFalse(e.reserve_costs(id, 42000000))
                self.assertEqual(e.summary(), before)
            finally:
                ledger.close()
