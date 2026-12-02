import tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.runtime import Runtime


class FreshnessTests(unittest.TestCase):
    def test_stale_chain_signal_never_reaches_prediction(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder) / "x.sqlite")
            e = Engine(ledger)
            e.initialize(300000000, "wallet", "paper")
            r = Runtime(e, None, None, None, None)
            r.fx = 100
            r.market.consume = lambda *a: [{"row": [], "mint": "m"}]
            r.process_event(
                {"transaction": {"blockTime": time.time() - 180}, "slot": 1}
            )
            self.assertEqual(r.counts["stale_chain_signal_batches"], 1)
            self.assertGreater(r.counts["max_chain_to_processing_seconds"], 179)
            ledger.close()

    def test_fresh_held_mark_beats_backlogged_model_mark(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder) / "x.sqlite")
            e = Engine(ledger)
            e.initialize(300000000, "wallet", "paper")
            e.entries_enabled = True
            id = e.reserve_buy("a", "m", 100, 1000, time.time())
            e.prepared(id, "buy", "sig", "", 100, {})
            e.fill("sig", 5000, 5000000, 0, 0, time.time(), 100)
            r = Runtime(e, None, None, None, None)
            r.market.marks["m"] = (1100, time.time() - 180)
            r.exit_marks["m"] = (800, time.time())
            launched = []
            r.launch = lambda *args: launched.append(args)
            r.check_exits()
            self.assertEqual(launched, [(id, "sell")])
            self.assertEqual(e.state["positions"][id]["exit_reason"], "stop_loss")
            ledger.close()


class HeldFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_owned_price_stream_triggers_without_model_processing(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder) / "x.sqlite")
            e = Engine(ledger)
            e.initialize(300000000, "wallet", "paper")
            e.entries_enabled = True
            id = e.reserve_buy("a", "m", 100, 1000, time.time())
            e.state["positions"][id]["pool"] = "pool"
            e.prepared(id, "buy", "sig", "", 100, {})
            e.fill("sig", 5000, 5000000, 0, 0, time.time(), 100)
            r = Runtime(e, None, None, None, None)
            r.fx = 100
            r.market.marks["m"] = (1100, time.time() - 180)
            launched = []

            def launch(*args):
                launched.append(args)
                r.running = False

            r.launch = launch

            async def stream(session, key, watched, metrics):
                self.assertIn("pool", watched())
                yield {
                    "transaction": {},
                    "slot": 1,
                    "transactionIndex": 0,
                    "_zeta_pool": "pool",
                }

            def consume(market, *args):
                market.marks["m"] = (800, time.time())
                return []

            with (
                patch("zeta.execution.transport.targeted_stream", stream),
                patch("zeta.execution.runtime.Market.consume", consume),
            ):
                await r.held_price_loop()
            self.assertEqual(launched, [(id, "sell")])
            ledger.close()
