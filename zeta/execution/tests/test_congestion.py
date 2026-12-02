"""Offline scheduling/delivery checks. No network or funded keys."""

import asyncio, json, sqlite3, tempfile, time, unittest
from pathlib import Path
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.runtime import Runtime, ExitPriorityWorkers
from zeta.execution.broker import Broker, BuildError


class CongestionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.tmp.name) / "ledger.sqlite")
        self.e = Engine(self.ledger)
        self.e.initialize(300_000_000, "wallet", "paper")
        self.e.entries_enabled = True
        self.r = Runtime(self.e, None, None, None, None, paper=True)
        self.r.fx = 100

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def reserve(self, mint, signal):
        self.r.market.marks[mint] = (1000, time.time())
        return self.e.reserve_buy(signal, mint, 100, 1000, time.time())

    async def test_exit_blocks_only_own_mint_and_capacity_stays_reserved(self):
        first = self.reserve("A", "first")
        await self.r.trade(first, "buy")
        self.e.exits(time.time() + 301, {})
        self.assertIsNone(self.reserve("A", "blocked"))
        for i in range(9):
            self.assertIsNotNone(self.reserve("B", str(i)))
        self.assertIsNone(self.reserve("C", "full"))
        self.e.check()

    async def test_queued_buy_yields_to_new_same_coin_exit(self):
        first = self.reserve("A", "first")
        await self.r.trade(first, "buy")
        second = self.reserve("A", "second")
        self.e.exits(time.time() + 301, {})
        await self.r.trade(second, "buy")
        self.assertEqual(self.e.state["positions"][second]["state"], "BUY_FAILED")
        self.assertEqual(self.e.state["positions"][first]["state"], "EXIT_REQUIRED")

    async def test_exit_worker_priority(self):
        pool = ExitPriorityWorkers(1)
        order = []

        async def work(side):
            async with pool.slot(side):
                order.append(side)

        async with pool.slot("buy"):
            b = asyncio.create_task(work("buy"))
            await asyncio.sleep(0)
            s = asyncio.create_task(work("sell"))
            await asyncio.sleep(0)
        await asyncio.gather(b, s)
        self.assertEqual(order, ["sell", "buy"])

    async def test_cancelled_exit_waiter_does_not_block_buys(self):
        pool = ExitPriorityWorkers(1)

        async def wait():
            async with pool.slot("sell"):
                pass

        async with pool.slot("buy"):
            task = asyncio.create_task(wait())
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        async with pool.slot("buy"):
            self.assertEqual(pool.exits, 0)

    async def test_unknown_receipt_releases_global_worker_but_keeps_mint(self):
        gate = asyncio.Event()
        submits = []

        class Fake:
            async def build(_, p, side):
                return dict(
                    signature=p["id"], wire="mock", last_valid_height=100, quote={}
                )

            async def submit(_, wire):
                submits.append(wire)
                return list(self.e.state["attempts"])[-1]

        self.r.broker = Fake()
        self.r.paper = False
        self.r.worker_limit = ExitPriorityWorkers(1)

        async def reconcile(sig):
            await gate.wait()
            self.e.failed(sig, proven=True)

        self.r.reconcile_one = reconcile
        a = self.reserve("A", "first")
        b = self.reserve("B", "second")
        tasks = [asyncio.create_task(self.r.trade(x, "buy")) for x in (a, b)]
        try:
            for _ in range(20):
                if len(submits) == 2:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(len(submits), 2)
            self.assertTrue(self.r.mint_locks["A"].locked())
            self.assertEqual(self.r.worker_limit.active, 0)
        finally:
            gate.set()
            await asyncio.gather(*tasks)

    async def test_owned_lots_sell_while_buy_and_sell_receipts_are_unknown(self):
        ids = [self.reserve("A", str(i)) for i in range(2)]
        for id in ids:
            await self.r.trade(id, "buy")
        pending = self.reserve("A", "pending")
        gate = asyncio.Event()
        submits = []

        class Fake:
            async def build(_, p, side):
                return dict(
                    signature=p["id"], wire=p["id"], last_valid_height=100, quote={}
                )

            async def submit(_, wire):
                submits.append(wire)
                return wire

        self.r.broker = Fake()
        self.r.paper = False

        async def reconcile(sig):
            await gate.wait()
            self.e.failed(sig, proven=True)

        self.r.reconcile_one = reconcile
        tasks = [asyncio.create_task(self.r.trade(pending, "buy"))]
        try:
            for _ in range(30):
                if pending in submits:
                    break
                await asyncio.sleep(0.01)
            self.assertIn(pending, submits)
            self.e.exits(time.time() + 301, {})
            tasks.extend(asyncio.create_task(self.r.trade(id, "sell")) for id in ids)
            for _ in range(30):
                if len(submits) == 3:
                    break
                await asyncio.sleep(0.01)
            self.assertCountEqual(submits, [pending] + ids)
            self.assertTrue(self.r.mint_locks["A"].locked())
            for id in ids:
                self.assertGreater(self.e.state["positions"][id]["tokens"], 0)
            self.e.check()
        finally:
            gate.set()
            await asyncio.gather(*tasks)

    async def test_all_23_exits_start_despite_occupied_entry_workers(self):
        from zeta.execution.config import Settings, PILOT_LIMITS

        self.e.settings = Settings(
            position_usd=1, cap_usd=23, max_positions=23, **PILOT_LIMITS
        )
        self.e.apply_wallet23_plan(300_000_000, 100)
        ids = []
        for i in range(23):
            id = self.reserve("A", str(i))
            ids.append(id)
            await self.r.trade(id, "buy")
        self.e.exits(time.time() + 301, {})
        builds = []
        submits = []
        build_gate = asyncio.Event()
        receipt_gate = asyncio.Event()

        class Fake:
            async def build(_, p, side):
                builds.append(p["id"])
                await build_gate.wait()
                return dict(
                    signature=p["id"], wire=p["id"], last_valid_height=100, quote={}
                )

            async def submit(_, wire):
                submits.append(wire)
                return wire

        self.r.broker = Fake()
        self.r.paper = False

        async def reconcile(sig):
            await receipt_gate.wait()
            self.e.failed(sig, proven=True)

        self.r.reconcile_one = reconcile
        try:
            async with (
                self.r.worker_limit.slot("buy"),
                self.r.worker_limit.slot("buy"),
                self.r.mint_workers["A"].slot("buy"),
            ):
                for id in ids:
                    self.r.launch(id, "sell")
                    self.r.launch(id, "sell")
                for _ in range(50):
                    if len(builds) == 23:
                        break
                    await asyncio.sleep(0.01)
                self.assertCountEqual(builds, ids)
                build_gate.set()
                for _ in range(50):
                    if len(submits) == 23:
                        break
                    await asyncio.sleep(0.01)
                self.assertCountEqual(submits, ids)
                self.assertEqual(len(self.r.tasks), 23)
                self.assertEqual(
                    sum(not a["resolved"] for a in self.e.state["attempts"].values()),
                    23,
                )
                self.e.check()
        finally:
            build_gate.set()
            receipt_gate.set()
            await asyncio.gather(*list(self.r.tasks.values()))

    async def test_prepared_buys_dispatch_independently_of_workers_and_same_mint_receipts(
        self,
    ):
        from zeta.execution.config import Settings, PILOT_LIMITS

        self.e.settings = Settings(
            position_usd=1, cap_usd=23, max_positions=23, **PILOT_LIMITS
        )
        self.e.apply_wallet23_plan(300_000_000, 100)
        ids = [self.reserve("A", str(i)) for i in range(23)]
        submitted = []
        gate = asyncio.Event()

        class Fake:
            independent_dispatch = True

            async def build(_, p, side):
                return dict(
                    signature=p["id"],
                    wire=p["id"],
                    last_valid_height=100,
                    quote={},
                    costs={"setup_lamports": 0},
                )

            async def submit(_, wire):
                submitted.append(wire)
                return wire

        self.r.broker = Fake()
        self.r.paper = False

        async def reconcile(sig):
            await gate.wait()
            self.e.failed(sig, proven=True)

        self.r.reconcile_one = reconcile
        tasks = []
        try:
            async with (
                self.r.mint_locks["A"],
                self.r.mint_workers["A"].slot("buy"),
                self.r.worker_limit.slot("buy"),
                self.r.worker_limit.slot("buy"),
            ):
                tasks = [asyncio.create_task(self.r.trade(id, "buy")) for id in ids]
                for _ in range(50):
                    if len(submitted) == 23:
                        break
                    await asyncio.sleep(0.01)
                self.assertCountEqual(submitted, ids)
                self.assertEqual(
                    sum(not a["resolved"] for a in self.e.state["attempts"].values()),
                    23,
                )
                self.e.check()
        finally:
            gate.set()
            await asyncio.gather(*tasks)

    async def test_cold_exit_preparation_does_not_install_two_second_retry_delay(self):
        id = self.reserve("A", "first")
        await self.r.trade(id, "buy")
        self.e.exits(time.time() + 301, {})

        class Fake:
            independent_dispatch = True
            ready = False

            def exit_ready(_, p):
                return _.ready

        self.r.broker = Fake()
        self.r.launch(id, "sell")
        self.assertNotIn(id, self.r.tasks)
        self.assertNotIn("next_exit_attempt", self.e.state["positions"][id])
        self.r.broker.ready = True
        self.r.launch(id, "sell")
        await asyncio.gather(*list(self.r.tasks.values()))
        self.assertEqual(self.e.state["positions"][id]["state"], "CLOSED")

    async def test_trigger_records_preceding_mark_and_crossing(self):
        id = self.reserve("A", "first")
        await self.r.trade(id, "buy")
        self.r.launch = lambda *args: None
        self.r.check_exits()
        self.r.market.marks["A"] = (700, time.time())
        self.r.check_exits()
        self.r.check_exits()
        rows = self.ledger.db.execute(
            "select data from events where kind='exit_observation'"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        d = json.loads(rows[0][0])
        self.assertEqual(d["previous_mark"][0], 1000)
        self.assertEqual(d["current_mark"][0], 700)

    async def test_diagnostics_do_not_log_provider_secret(self):
        error = BuildError("quote", RuntimeError("https://provider/?api-key=SECRET"))
        self.r.record_error("build", "id", "buy", error)
        with sqlite3.connect(Path(self.tmp.name) / "ledger.sqlite") as db:
            text = db.execute(
                "select data from events where kind='order_error'"
            ).fetchone()[0]
        self.assertNotIn("SECRET", text)
        self.assertEqual(json.loads(text)["stage"], "quote")
        self.assertEqual(error.reason, "unclassified")

    async def test_rebroadcast_throttle_preserves_original_submission(self):
        calls = []

        class Fake:
            async def rebroadcast(_, a):
                calls.append(a["wire"])
                return "sent"

        self.r.broker = Fake()
        a = dict(
            side="sell",
            position="id",
            signature="sig",
            wire="same",
            prepared_at=time.time() - 10,
            submitted_at=time.time() - 5,
        )
        initial = a["submitted_at"]
        await self.r.rebroadcast_pending(a)
        await self.r.rebroadcast_pending(a)
        self.assertEqual(calls, ["same"])
        self.assertEqual(a["submitted_at"], initial)


class RebroadcastTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_wire_only_while_valid_and_unseen(self):
        class RPC:
            def __init__(self):
                self.status = None
                self.height = 99
                self.sent = []

            async def call(self, method, params):
                if method == "getSignatureStatuses":
                    return {"value": [self.status]}
                if method == "getBlockHeight":
                    return self.height
                self.sent.append(params[0])
                return "sig"

        rpc = RPC()
        broker = object.__new__(Broker)
        broker.rpc = rpc
        a = dict(signature="sig", wire="original bytes", last_valid_height=100)
        self.assertEqual(await broker.rebroadcast(a), "sent")
        rpc.status = {"confirmationStatus": "processed"}
        self.assertEqual(await broker.rebroadcast(a), "seen")
        rpc.status = None
        rpc.height = 101
        self.assertEqual(await broker.rebroadcast(a), "past_valid_height")
        self.assertEqual(rpc.sent, ["original bytes"])
