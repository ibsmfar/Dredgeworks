import asyncio, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from zeta.execution.activation import history, merge, activated_stream
from zeta.execution.runtime import Runtime
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.market import PUMP, PROGRAM
from test_market import transaction, migration, buy, POOL


def event(sig, index, events=(), slot=10):
    return {
        "slot": slot,
        "transactionIndex": index,
        "transaction": transaction(sig, events),
    }


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_exhaust_short_page_with_token_and_preserve_chain_index(self):
        grad = event("grad", 1)

        class RPC:
            def __init__(self):
                self.calls = []

            async def call(self, method, params):
                self.calls.append((method, params))
                if method == "getSlot":
                    return 10
                if params[1].get("paginationToken"):
                    return {"data": []}
                return {
                    "data": [
                        {**grad["transaction"], "slot": 10, "transactionIndex": 1}
                    ],
                    "paginationToken": "next",
                }

        rpc = RPC()
        end, rows = await history(rpc, POOL, grad)
        self.assertEqual(end, 10)
        self.assertEqual(len(rpc.calls), 4)
        self.assertEqual(rows[0]["transactionIndex"], 1)
        self.assertEqual(rpc.calls[-1][1][1]["filters"]["slot"], {"gte": 10, "lte": 10})

    async def test_pagination_cycle_rejected(self):
        class RPC:
            async def call(self, method, params):
                if method == "getSlot":
                    return 10
                return {
                    "data": [
                        {**transaction("a", []), "slot": 10, "transactionIndex": 1}
                    ],
                    "paginationToken": "repeat",
                }

        with self.assertRaisesRegex(RuntimeError, "did not advance"):
            await history(RPC(), POOL, event("a", 1))

    def test_merge_orders_deduplicates_and_requires_overlap(self):
        grad = event("grad", 1)
        a = event("a", 2)
        b = event("b", 3)
        c = event("c", 1, slot=11)
        rows = merge(grad, 10, [b, grad, a], [b, c, c])
        self.assertEqual(
            [e["transaction"]["transaction"]["signatures"][0] for e in rows],
            ["grad", "a", "b", "c"],
        )
        with self.assertRaisesRegex(RuntimeError, "overlap"):
            merge(grad, 10, [grad, a], [b])
        with self.assertRaisesRegex(RuntimeError, "overlap"):
            merge(grad, 10, [grad, a], [event("a", 4)])

    async def test_reader_buffers_while_rpc_waits_and_cancels_on_close(self):
        queue = asyncio.Queue()
        release = asyncio.Event()
        cancelled = asyncio.Event()
        grad = event("grad", 1)
        grad["_zeta_activation_gap_pools"] = [POOL]
        swap = event("swap", 2)
        swap["_zeta_pool"] = POOL

        async def source(*args, **kwargs):
            try:
                while True:
                    yield await queue.get()
            finally:
                cancelled.set()

        async def fetch(*args, **kwargs):
            await release.wait()
            return 10, [grad, swap]

        with (
            patch("zeta.execution.activation.targeted_stream", source),
            patch("zeta.execution.activation.history", fetch),
        ):
            feed = activated_stream(None, "test", lambda: {POOL: {}})
            await queue.put(grad)
            self.assertEqual(await feed.__anext__(), grad)
            await queue.put({"_zeta_pool_ack": POOL})
            await queue.put(swap)
            waiting = asyncio.create_task(feed.__anext__())
            for _ in range(10):
                await asyncio.sleep(0)
            self.assertTrue(queue.empty())
            self.assertFalse(waiting.done())
            release.set()
            result = await asyncio.wait_for(waiting, 1)
            self.assertEqual(len(result["_zeta_activation_history"]), 2)
            await feed.aclose()
            self.assertTrue(cancelled.is_set())


class ReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_atomic_replay_no_historical_orders_then_new_signal(self):
        class Yes:
            cutoff = 0.5

            def predict(self, row):
                return 0.8

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "paper.sqlite")
            try:
                engine = Engine(ledger)
                engine.initialize(251_503_319, "wallet", "paper")
                engine.entries_enabled = True
                r = Runtime(engine, Yes(), None, None, None)
                r.fx = 100.0
                r.fx_at = time.time()
                now = int(time.time())
                grad = event("grad", 1, [(PUMP, migration(start=now - 1))])
                grad["_zeta_activation_gap_pools"] = [POOL]
                first = event("first", 2, [(PROGRAM, buy(timestamp=now))])
                second = event("second", 3, [(PROGRAM, buy(timestamp=now))])
                r.process_event(grad)
                r.process_event(
                    {
                        "_zeta_pool": POOL,
                        "_zeta_activation_history": [grad, first, second],
                    }
                )
                self.assertTrue(r.market.coins[POOL]["eligible"])
                self.assertFalse(engine.state["positions"])
                self.assertEqual(r.counts["activation_feature_updates"], 2)
                self.assertEqual(r.counts["predictions"], 0)
                r.process_event({**second, "_zeta_pool": POOL})
                self.assertFalse(engine.state["positions"])
                r.process_event(
                    {
                        **event("fresh", 4, [(PROGRAM, buy(timestamp=now))]),
                        "_zeta_pool": POOL,
                    }
                )
                await asyncio.gather(*r.tasks.values())
                self.assertEqual(len(engine.state["positions"]), 1)
            finally:
                ledger.close()

    async def test_unknown_schema_never_commits_partial_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "paper.sqlite")
            try:
                engine = Engine(ledger)
                engine.initialize(251_503_319, "wallet", "paper")
                r = Runtime(engine, None, None, None, None)
                r.fx = 100.0
                r.fx_at = time.time()
                now = int(time.time())
                grad = event("grad", 1, [(PUMP, migration(start=now - 1))])
                grad["_zeta_activation_gap_pools"] = [POOL]
                r.process_event(grad)
                original = r.market.coins[POOL]
                bad = event("bad", 2, [(PROGRAM, buy(timestamp=now) + bytes(16))])
                r.process_event(
                    {"_zeta_pool": POOL, "_zeta_activation_history": [grad, bad]}
                )
                self.assertIs(r.market.coins[POOL], original)
                self.assertFalse(original["eligible"])
                self.assertEqual(r.counts["activation_replay_failures"], 1)
            finally:
                ledger.close()


class BoundsTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_leaves_gap_fenced_and_drains_later_notifications(self):
        queue = asyncio.Queue()
        stopped = asyncio.Event()
        metrics = {}
        grad = event("grad", 1)
        grad["_zeta_activation_gap_pools"] = [POOL]

        async def source(*args, **kwargs):
            while True:
                yield await queue.get()

        async def slow(*args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with (
            patch("zeta.execution.activation.targeted_stream", source),
            patch("zeta.execution.activation.history", slow),
            patch("zeta.execution.activation.TIMEOUT", 0.01),
        ):
            feed = activated_stream(None, "test", lambda: {POOL: {}}, metrics)
            await queue.put(grad)
            await feed.__anext__()
            await queue.put({"_zeta_pool_ack": POOL})
            waiting = asyncio.create_task(feed.__anext__())
            await asyncio.wait_for(stopped.wait(), 1)
            for _ in range(10):
                await asyncio.sleep(0)
            live = {**event("late", 2), "_zeta_pool": POOL}
            await queue.put(live)
            self.assertEqual(await asyncio.wait_for(waiting, 1), live)
            self.assertEqual(metrics["activation_failures"], 1)
            await feed.aclose()

    async def test_buffer_overflow_cancels_rpc(self):
        queue = asyncio.Queue()
        grad = event("grad", 1)
        grad["_zeta_activation_gap_pools"] = [POOL]

        async def source(*args, **kwargs):
            while True:
                yield await queue.get()

        async def slow(*args, **kwargs):
            await asyncio.Event().wait()

        with (
            patch("zeta.execution.activation.targeted_stream", source),
            patch("zeta.execution.activation.history", slow),
            patch("zeta.execution.activation.MAX_BYTES", 1),
        ):
            feed = activated_stream(None, "test", lambda: {POOL: {}})
            await queue.put(grad)
            await feed.__anext__()
            await queue.put({"_zeta_pool_ack": POOL})
            await queue.put({**event("swap", 2), "_zeta_pool": POOL})
            with self.assertRaisesRegex(RuntimeError, "buffer limit"):
                await feed.__anext__()
            await feed.aclose()


class ScopeTests(unittest.TestCase):
    def test_one_transaction_can_update_two_independent_pool_watches(self):
        from solders.pubkey import Pubkey
        from zeta.execution.market import Market

        pool2 = str(Pubkey.from_bytes(bytes([8]) * 32))
        m = Market()
        tx = transaction(
            "both",
            [
                (PUMP, migration()),
                (PUMP, migration(pool=pool2)),
                (PROGRAM, buy()),
                (PROGRAM, buy(pool=pool2)),
            ],
            keys=(POOL, pool2),
        )
        a = m.consume(tx, 10, 100.0, 1001, 1, pool_scope=POOL)
        b = m.consume(tx, 10, 100.0, 1001, 1, pool_scope=pool2)
        self.assertEqual(len(a), 1)
        self.assertEqual(len(b), 1)
        self.assertEqual(m.consume(tx, 10, 100.0, 1001, 1, pool_scope=POOL), [])


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_tip_behind_graduation_waits_for_its_slot(self):
        grad = event("grad", 1)

        class RPC:
            def __init__(self):
                self.options = None

            async def call(self, method, params):
                if method == "getSlot":
                    return 9 if params[0]["commitment"] == "processed" else 10
                self.options = params[1]
                return {
                    "data": [{**grad["transaction"], "slot": 10, "transactionIndex": 1}]
                }

        rpc = RPC()
        end, rows = await history(rpc, POOL, grad)
        self.assertEqual(end, 10)
        self.assertEqual(rpc.options["minContextSlot"], 10)
        self.assertEqual(len(rows), 1)

    async def test_missing_history_retried_at_fixed_slot_without_early_commit(self):
        queue = asyncio.Queue()
        calls = []
        metrics = {}
        grad = event("grad", 1)
        grad["_zeta_activation_gap_pools"] = [POOL]

        async def source(*args, **kwargs):
            while True:
                yield await queue.get()

        async def indexed(rpc, pool, g, end=None):
            calls.append(end)
            return 10, ([] if len(calls) == 1 else [grad])

        with (
            patch("zeta.execution.activation.targeted_stream", source),
            patch("zeta.execution.activation.history", indexed),
        ):
            feed = activated_stream(None, "test", lambda: {POOL: {}}, metrics)
            await queue.put(grad)
            await feed.__anext__()
            await queue.put({"_zeta_pool_ack": POOL})
            batch = await asyncio.wait_for(feed.__anext__(), 2)
            self.assertEqual(calls, [None, 10])
            self.assertEqual(metrics["activation_history_retries"], 1)
            self.assertEqual(batch["_zeta_activation_history"], [grad])
            await feed.aclose()

    async def test_changed_chain_order_is_not_retried_and_reason_is_recorded(self):
        queue = asyncio.Queue()
        metrics = {}
        grad = event("grad", 1)
        grad["_zeta_activation_gap_pools"] = [POOL]

        async def source(*args, **kwargs):
            while True:
                yield await queue.get()

        async def changed(*args, **kwargs):
            return 10, [event("grad", 2)]

        with (
            patch("zeta.execution.activation.targeted_stream", source),
            patch("zeta.execution.activation.history", changed),
        ):
            feed = activated_stream(None, "test", lambda: {POOL: {}}, metrics)
            await queue.put(grad)
            await feed.__anext__()
            await queue.put({"_zeta_pool_ack": POOL})
            waiting = asyncio.create_task(feed.__anext__())
            for _ in range(20):
                await asyncio.sleep(0)
            await queue.put(event("next", 3))
            await asyncio.wait_for(waiting, 1)
            self.assertEqual(metrics["activation_failures"], 1)
            self.assertEqual(
                metrics["activation_errors"][0]["reason"], "Catch-up overlap changed"
            )
            self.assertNotIn("activation_history_retries", metrics)
            await feed.aclose()


class BackendLagTests(unittest.IsolatedAsyncioTestCase):
    async def test_context_lag_retries_exact_same_range(self):
        from unittest.mock import AsyncMock

        class RPC:
            def __init__(self):
                self.options = []

            async def call(self, method, params):
                if method == "getSlot":
                    return 10
                self.options.append(dict(params[1]))
                if len(self.options) < 3:
                    raise RuntimeError("RPC error -32016: getTransactionsForAddress")
                return {"data": []}

        rpc = RPC()
        with patch("zeta.execution.activation.asyncio.sleep", new_callable=AsyncMock):
            end, rows = await history(rpc, POOL, event("g", 1))
        self.assertEqual(len(rpc.options), 3)
        self.assertTrue(all(o == rpc.options[0] for o in rpc.options))
        self.assertEqual(end, 10)

    async def test_context_lag_retry_exhaustion_is_bounded(self):
        from unittest.mock import AsyncMock

        class RPC:
            n = 0

            async def call(self, method, params):
                if method == "getSlot":
                    return 10
                self.n += 1
                raise RuntimeError("RPC error -32016: getTransactionsForAddress")

        rpc = RPC()
        with patch("zeta.execution.activation.asyncio.sleep", new_callable=AsyncMock):
            with self.assertRaisesRegex(RuntimeError, "-32016"):
                await history(rpc, POOL, event("g", 1))
        self.assertEqual(rpc.n, 6)
