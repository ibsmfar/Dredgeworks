import asyncio, tempfile, time, unittest
from pathlib import Path
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.runtime import Runtime


class BoundedRunTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.sqlite"
        self.ledger = Ledger(self.path)
        self.e = Engine(self.ledger)
        self.e.initialize(251503319, "wallet", "paper")
        self.e.entries_enabled = True

        class Broker:
            async def fx(self):
                return 100.0

        self.r = Runtime(self.e, None, Broker(), None, None, paper=True)
        self.r.fx = 100.0

        async def feed():
            while self.r.running:
                self.r.market.marks["mint"] = (1000.0, time.time())
                await asyncio.sleep(0.01)

        self.r.feed_loop = feed

    async def asyncTearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def position(self):
        id = self.e.reserve_buy("a", "mint", 100.0, 1000.0, time.time())
        self.e.state["positions"][id]["pool"] = "pool"
        return id

    async def test_closed_window_rejects_new_and_queued_buys(self):
        id = self.position()
        self.r.close_entry_window()
        self.assertIsNone(self.e.reserve_buy("b", "mint", 100.0, 1000.0, time.time()))
        await self.r.trade(id, "buy")
        self.assertEqual(self.e.state["positions"][id]["state"], "BUY_FAILED")
        self.assertEqual(self.e.state["cash"], self.e.state["trading_initial"])

    async def test_inventory_remains_managed_until_timeout(self):
        id = self.position()
        self.r.market.marks["mint"] = (1000.0, time.time())
        await self.r.trade(id, "buy")
        self.e.state["positions"][id]["entry_at"] = time.time() - 299.8
        task = asyncio.create_task(self.r.run(entry_seconds=0.02))
        await asyncio.sleep(0.06)
        self.assertTrue(self.e.state["entry_window_closed"])
        self.assertFalse(task.done())
        self.assertEqual(self.e.state["positions"][id]["state"], "OPEN")
        await asyncio.wait_for(task, 2)
        self.assertEqual(self.e.state["positions"][id]["state"], "CLOSED")
        self.assertEqual(self.e.state["positions"][id]["exit_reason"], "timeout")
        self.assertFalse(self.r.tasks)
        self.e.check()

    async def test_unknown_transaction_prevents_clean_stop(self):
        id = self.position()
        self.e.prepared(id, "buy", "pending", "wire", 100, {})
        self.e.unknown("pending")
        release = asyncio.Event()

        async def resolve(a):
            return ("expired", None) if release.is_set() else ("unknown", None)

        self.r.broker.resolve = resolve
        task = asyncio.create_task(self.r.run(entry_seconds=0.02))
        await asyncio.sleep(0.07)
        self.assertFalse(task.done())
        self.assertEqual(self.e.state["positions"][id]["state"], "BUY_UNKNOWN")
        release.set()
        await asyncio.wait_for(task, 2)
        self.assertEqual(self.e.state["positions"][id]["state"], "BUY_FAILED")

    async def test_restart_preserves_expired_deadline(self):
        deadline = time.time() - 1
        self.e.state["entry_deadline"] = deadline
        self.e._save("test", {})
        self.ledger.close()
        self.ledger = Ledger(self.path)
        self.e = Engine(self.ledger)
        self.r.engine = self.e
        await asyncio.wait_for(self.r.run(entry_seconds=300), 1)
        self.assertEqual(self.e.state["entry_deadline"], deadline)
        self.assertFalse(self.e.entries_enabled)

    async def test_explicit_new_session_preserves_money_and_history(self):
        self.e.state["entry_deadline"] = time.time() - 10
        self.r.close_entry_window()
        fields = (
            "cash",
            "fees_available",
            "fees_spent",
            "setup_locked",
            "protected_lamports",
            "trading_initial",
        )
        before = {k: self.e.state[k] for k in fields}
        await asyncio.wait_for(self.r.run(entry_seconds=0.02, new_session=True), 2)
        self.assertEqual(before, {k: self.e.state[k] for k in fields})
        self.assertGreater(self.e.state["entry_deadline"], time.time() - 2)

    async def test_new_session_refuses_inventory_before_recovery(self):
        id = self.position()
        self.r.close_entry_window()
        with self.assertRaises(ValueError):
            await self.r.run(entry_seconds=0.02, new_session=True)
        self.assertEqual(self.e.state["positions"][id]["state"], "BUY_RESERVED")

    async def test_parallel_drain_keeps_feed_alive_until_paper_finishes(self):
        class Shadow:
            def complete(self):
                return time.time() >= until

        until = time.time() + 0.1
        self.r.shadow = Shadow()
        await asyncio.wait_for(self.r.drain(), 1)
        self.assertGreaterEqual(time.time(), until)

    async def test_hour_requires_explicit_parallel_mode(self):
        with self.assertRaises(ValueError):
            await self.r.run(entry_seconds=3600)

    async def test_twenty_minute_deadline_is_persisted_on_shutdown(self):
        started = time.time()
        task = asyncio.create_task(self.r.run(entry_seconds=1200))
        try:
            for _ in range(30):
                if "entry_deadline" in self.e.state:
                    break
                await asyncio.sleep(0.01)
            deadline = self.e.state["entry_deadline"]
            self.assertGreaterEqual(deadline, started + 1200)
            self.assertLess(deadline, started + 1201)
            self.r.close_entry_window()
            # Cancel rather than waiting twenty minutes in an offline test.
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.e.state["entry_deadline"], deadline)
        self.assertTrue(self.e.state["entry_window_closed"])
