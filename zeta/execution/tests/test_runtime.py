import asyncio, tempfile, time, unittest
from pathlib import Path
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.config import Settings
from zeta.execution.runtime import Runtime
from zeta.execution.broker import actual_fill


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_paper_entry_and_independent_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger, Settings())
                e.initialize(300_000_000, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, None, None, None, None, paper=True)
                r.fx = 100.0
                r.market.marks["mint"] = (1000.0, time.time())
                id = e.reserve_buy("signal", "mint", 100.0, 1000.0, time.time())
                await r.trade(id, "buy")
                self.assertEqual(e.state["positions"][id]["state"], "OPEN")
                due = e.exits(e.state["positions"][id]["entry_at"] + 300, {})
                self.assertEqual(due, [id])
                await r.trade(id, "sell")
                self.assertEqual(e.state["positions"][id]["state"], "CLOSED")
                e.check()
            finally:
                ledger.close()

    async def test_late_queued_buy_cancelled_without_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger)
                e.initialize(300_000_000, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, None, None, None, None, paper=True)
                r.fx = 100.0
                r.market.marks["mint"] = (1000.0, time.time())
                id = e.reserve_buy("signal", "mint", 100.0, 1000.0, time.time())
                e.state["positions"][id]["signal_received_at"] -= 5
                await r.trade(id, "buy")
                self.assertEqual(e.state["cash"], 100_000_000)
            finally:
                ledger.close()


class FillTests(unittest.TestCase):
    def tx(self):
        return {
            "version": 0,
            "transaction": {
                "message": {"accountKeys": ["wallet", "ata"], "instructions": []}
            },
            "blockTime": 100,
            "meta": {
                "err": None,
                "fee": 5000,
                "preBalances": [10000000, 0],
                "postBalances": [4000000, 995000],
                "preTokenBalances": [],
                "postTokenBalances": [
                    {
                        "owner": "wallet",
                        "mint": "mint",
                        "uiTokenAmount": {"amount": "100"},
                    }
                ],
            },
        }

    def test_fill_separates_rent_and_fee(self):
        f = actual_fill(self.tx(), "wallet", "mint", "buy")
        self.assertEqual(f["quote_lamports"], 5000000)
        self.assertEqual(f["setup"], 995000)

    def test_failed_attempt_is_not_fill(self):
        t = self.tx()
        t["meta"]["err"] = {"InstructionError": [1, "error"]}
        self.assertEqual(
            actual_fill(t, "wallet", "mint", "buy"), {"failed": True, "fee": 5000}
        )


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_repeated_signals_get_independent_lots_and_timeouts(self):
        from test_market import transaction, migration, buy, POOL, MINT
        from zeta.execution.market import PUMP, PROGRAM

        class Yes:
            cutoff = 0.5

            def predict(self, row):
                return 0.8

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger)
                e.initialize(251_503_319, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, Yes(), None, None, None, paper=True)
                r.fx = 100.0
                r.fx_at = time.time()
                r.process_event(
                    {
                        "transaction": transaction(
                            "one",
                            [
                                (PUMP, migration(start=int(time.time()) - 1)),
                                (PROGRAM, buy(timestamp=int(time.time()))),
                            ],
                        ),
                        "slot": 10,
                        "transactionIndex": 1,
                    }
                )
                await asyncio.gather(*list(r.tasks.values()))
                r.process_event(
                    {
                        "transaction": transaction(
                            "two", [(PROGRAM, buy(timestamp=int(time.time())))]
                        ),
                        "slot": 10,
                        "transactionIndex": 2,
                    }
                )
                await asyncio.gather(*list(r.tasks.values()))
                lots = list(e.state["positions"].values())
                self.assertEqual(len(lots), 2)
                self.assertTrue(all(p["state"] == "OPEN" for p in lots))
                self.assertNotEqual(lots[0]["id"], lots[1]["id"])
                lots[0]["entry_at"] = time.time() - 301
                self.assertEqual(e.exits(time.time(), {}), [lots[0]["id"]])
                await r.trade(lots[0]["id"], "sell")
                self.assertEqual(lots[1]["state"], "OPEN")
                self.assertEqual(lots[1]["tokens"], 500000)
                e.check()
            finally:
                ledger.close()

    async def test_stale_fx_does_not_discard_market_history(self):
        from test_market import transaction, migration, buy, POOL
        from zeta.execution.market import PUMP, PROGRAM

        class Yes:
            cutoff = 0.5

            def predict(self, row):
                return 0.8

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger)
                e.initialize(251_503_319, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, Yes(), None, None, None, paper=True)
                r.fx = 100.0
                r.fx_at = time.time() - 60
                r.process_event(
                    {
                        "transaction": transaction(
                            "one",
                            [
                                (PUMP, migration(start=int(time.time()) - 1)),
                                (PROGRAM, buy(timestamp=int(time.time()))),
                            ],
                        ),
                        "slot": 10,
                        "transactionIndex": 1,
                    }
                )
                self.assertEqual(r.market.counts["feature_updates"], 1)
                self.assertEqual(r.counts["stale_fx_entry_skips"], 1)
                self.assertFalse(e.state["positions"])
            finally:
                ledger.close()

    async def test_timeout_with_stale_mark_remains_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger)
                e.initialize(251_503_319, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, None, None, None, None, paper=True)
                r.fx = 100.0
                r.market.marks["mint"] = (1000.0, time.time())
                id = e.reserve_buy("signal", "mint", 100.0, 1000.0, time.time())
                await r.trade(id, "buy")
                p = e.state["positions"][id]
                p["entry_at"] = time.time() - 301
                r.market.marks["mint"] = (1000.0, time.time() - 10)
                self.assertEqual(e.exits(time.time(), {}), [id])
                await r.trade(id, "sell")
                self.assertEqual(p["state"], "EXIT_REQUIRED")
                self.assertGreater(p["tokens"], 0)
            finally:
                ledger.close()

    async def test_activation_gap_blocks_even_a_positive_migration_transaction(self):
        from test_market import transaction, migration, buy, POOL
        from zeta.execution.market import PUMP, PROGRAM

        class Yes:
            cutoff = 0.5

            def predict(self, row):
                return 0.8

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger)
                e.initialize(251_503_319, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, Yes(), None, None, None, paper=True)
                r.fx = 100.0
                r.fx_at = time.time()
                r.process_event(
                    {
                        "transaction": transaction(
                            "one",
                            [
                                (PUMP, migration(start=int(time.time()) - 1)),
                                (PROGRAM, buy(timestamp=int(time.time()))),
                            ],
                        ),
                        "slot": 10,
                        "transactionIndex": 1,
                        "_zeta_activation_gap_pools": [POOL],
                    }
                )
                self.assertFalse(e.state["positions"])
                self.assertFalse(r.market.coins[POOL]["eligible"])
                self.assertTrue(r.market.coins[POOL]["activation_gap"])
                self.assertEqual(r.counts["activation_gaps"], 1)
            finally:
                ledger.close()

    async def test_restart_restores_exit_only_pool_watch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.sqlite")
            try:
                e = Engine(ledger)
                e.initialize(251_503_319, "wallet", "paper")
                e.entries_enabled = True
                r = Runtime(e, None, None, None, None, paper=True)
                r.fx = 100.0
                r.market.marks["mint"] = (1000.0, time.time())
                id = e.reserve_buy("signal", "mint", 100.0, 1000.0, time.time())
                e.state["positions"][id]["pool"] = "pool"
                await r.trade(id, "buy")
                restarted = Runtime(e, None, None, None, None, paper=True)
                await restarted.recover()
                self.assertIn("pool", restarted.market.coins)
                self.assertFalse(restarted.market.coins["pool"]["eligible"])
                restarted.market.expire(time.time() + 43201, ["mint"])
                self.assertIn("pool", restarted.market.coins)
            finally:
                ledger.close()
