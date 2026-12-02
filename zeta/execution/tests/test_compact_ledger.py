import json, tempfile, unittest
from pathlib import Path
from zeta.execution.ledger import Ledger
from zeta.execution.engine import Engine


class CompactLedgerTests(unittest.TestCase):
    def test_history_recovery_and_small_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite"
            ledger = Ledger(path)
            e = Engine(ledger)
            e.initialize(300000000, "wallet", "paper")
            e.entries_enabled = True
            for i in range(100):
                id = e.reserve_buy(str(i), "mint", 100, 1000, 10, now=10)
                e.cancel_unsent(id)
            state = ledger.load()
            raw = ledger.db.execute("select data from snapshot").fetchone()[0]
            self.assertEqual(len(state["positions"]), 100)
            self.assertEqual(len(state["seen_signals"]), 100)
            self.assertEqual(json.loads(raw)["positions"], {})
            self.assertLess(len(raw), 2500)
            before = raw
            e._save(
                "worker_started",
                {"position": "test", "side": "sell", "queue_seconds": 0},
            )
            self.assertEqual(
                ledger.db.execute("select data from snapshot").fetchone()[0], before
            )
            ledger.close()
            ledger = Ledger(path)
            restored = ledger.load()
            self.assertEqual(restored, state)
            e = Engine(ledger)
            e.entries_enabled = True
            self.assertIsNone(e.reserve_buy("1", "mint", 100, 1000, 10, now=10))
            e.check()
            ledger.close()

    def test_unknown_attempt_survives_and_completed_attempt_is_recovered(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder) / "ledger.sqlite")
            e = Engine(ledger)
            e.initialize(300000000, "wallet", "paper")
            e.entries_enabled = True
            id = e.reserve_buy("a", "mint", 100, 1000, 10, now=10)
            e.prepared(id, "buy", "sig", "dummy-wire", 100, {})
            e.unknown("sig")
            self.assertFalse(ledger.load()["attempts"]["sig"]["resolved"])
            e.failed("sig", proven=True)
            self.assertTrue(ledger.load()["attempts"]["sig"]["resolved"])
            self.assertEqual(ledger.load()["positions"][id]["state"], "BUY_FAILED")
            ledger.close()
