import tempfile, time, unittest, json
from pathlib import Path
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.config import Settings


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.sqlite"
        self.ledger = Ledger(self.path)
        self.e = Engine(
            self.ledger, Settings(max_fee_lamports=10000, max_setup_lamports=100000)
        )
        self.e.initialize(300_000_000, "test-wallet", "paper")
        self.e.entries_enabled = True

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def buy(self, signal="a"):
        return self.e.reserve_buy(signal, "mint", 100.0, 1000.0, 10.0, now=10.0)

    def fillbuy(self, id, sig="sig"):
        self.e.prepared(id, "buy", sig, "wire", 100, {})
        self.e.submitted(sig)
        self.e.fill(sig, 5000, 5_000_000, 5000, 0, 10.0, 100.0)

    def test_cap_includes_pending(self):
        ids = [self.buy(str(i)) for i in range(11)]
        self.assertEqual(sum(x is not None for x in ids), 10)
        self.assertEqual(self.e.summary()["committed_usd"], 5)

    def test_duplicate_signal_and_staleness(self):
        self.buy()
        self.assertIsNone(self.buy())
        self.assertIsNone(self.e.reserve_buy("old", "mint", 100.0, 1000.0, 10, now=12))

    def test_uncertain_buy_holds_funds_and_cannot_cancel(self):
        id = self.buy()
        self.e.prepared(id, "buy", "sig", "wire", 100, {})
        self.e.unknown("sig")
        self.assertEqual(self.e.state["cash"], 95_000_000)
        with self.assertRaises(ValueError):
            self.e.cancel_unsent(id)
        with self.assertRaises(ValueError):
            self.e.failed("sig")

    def test_timeout_without_market_events(self):
        id = self.buy()
        self.fillbuy(id)
        self.assertEqual(self.e.exits(310, {}), [id])
        self.assertEqual(self.e.state["positions"][id]["exit_reason"], "timeout")

    def test_two_lots_cannot_double_sell(self):
        a = self.buy("a")
        b = self.buy("b")
        self.fillbuy(a, "a")
        self.fillbuy(b, "b")
        self.e.exits(11, {"mint": 1300.0})
        self.e.prepared(a, "sell", "sell", "wire", 100, {})
        with self.assertRaises(ValueError):
            self.e.prepared(a, "sell", "sell2", "wire", 100, {})
        self.e.fill("sell", 5000, 6_500_000, 5000, 0, 12.0, 100.0)
        self.e.fill("sell", 5000, 6_500_000, 5000, 0, 12.0, 100.0)
        self.assertEqual(self.e.state["positions"][b]["tokens"], 5000)
        self.assertEqual(self.e.state["gross_pnl_lamports"], 1_500_000)

    def test_failed_exit_stays_open(self):
        id = self.buy()
        self.fillbuy(id)
        self.e.exits(310, {})
        self.e.prepared(id, "sell", "sell", "wire", 100, {})
        self.e.failed("sell", 5000, True)
        self.assertEqual(self.e.state["positions"][id]["state"], "EXIT_REQUIRED")
        self.assertEqual(self.e.state["positions"][id]["tokens"], 5000)

    def test_restart_does_not_expand_budget(self):
        id = self.buy()
        self.fillbuy(id)
        self.ledger.close()
        self.ledger = Ledger(self.path)
        e = Engine(self.ledger)
        e.initialize(900_000_000, "test-wallet", "paper")
        self.assertFalse(e.entries_enabled)
        self.assertEqual(e.state["protected_lamports"], 150_000_000)
        self.assertEqual(e.state["trading_initial"], 100_000_000)

    def test_single_writer_lock(self):
        with self.assertRaises(RuntimeError):
            Ledger(self.path)

    def test_fee_budget_never_uses_protected_half(self):
        self.e.settings = Settings(max_fee_lamports=30_000_000, max_setup_lamports=1)
        self.assertIsNone(self.buy())
        self.assertEqual(self.e.state["cash"], 100_000_000)

    def test_partial_buy_returns_unspent_cash(self):
        id = self.buy()
        self.e.prepared(id, "buy", "sig", "wire", 100, {})
        self.e.fill("sig", 5000, 4_000_000, 5000, 10000, 10.0, 100.0)
        self.assertEqual(self.e.state["cash"], 96_000_000)
        self.e.check()

    def test_full_bankroll_loss_no_negative_cash(self):
        for i in range(20):
            id = self.buy(str(i))
            self.fillbuy(id, str(i))
            self.e.exits(310, {})
            sig = "sell" + str(i)
            self.e.prepared(id, "sell", sig, "wire", 100, {})
            self.e.fill(sig, 5000, 0, 5000, 0, 311.0, 100.0)
        self.assertEqual(self.e.state["cash"], 0)
        self.assertEqual(
            self.e.state["alerts"][-1]["reason"], "trading_bankroll_exhausted"
        )
        self.assertIsNone(self.buy("after"))

    def test_confirmed_cost_overrun_records_inventory_and_preserves_exit_reserve(self):
        id = self.buy()
        self.e.prepared(id, "buy", "overrun", "wire", 100, {})
        # Consume the rest of the fee allocation as previously paid costs.
        s = self.e.state
        s["fees_spent"] += s["fees_available"]
        s["fees_available"] = 0
        protected = s["protected_lamports"]
        initial = s["fee_initial"]
        self.e.fill("overrun", 5000, 5_000_000, 10000, 1513840, 10.0, 100.0)
        p = s["positions"][id]
        self.assertEqual(p["state"], "OPEN")
        self.assertEqual(p["tokens"], 5000)
        self.assertEqual(p["fee_reserve"], 10000)
        self.assertEqual(s["fee_deficit_lamports"], 1513840)
        self.assertEqual(s["protected_lamports"], protected)
        self.assertEqual(s["fee_initial"], initial)
        self.e.entries_enabled = True
        self.assertIsNone(self.buy("blocked"))
        self.assertEqual(self.e.exits(310, {}), [id])
        self.assertTrue(self.e.reserve_exit_fee(id))
        self.e.fill("overrun", 5000, 5_000_000, 10000, 1513840, 10.0, 100.0)
        self.assertEqual(s["fee_deficit_lamports"], 1513840)
        self.e.prepared(id, "sell", "exit", "wire", 100, {})
        self.e.fill("exit", 5000, 4_000_000, 10000, 0, 311.0, 100.0)
        self.assertEqual(p["state"], "CLOSED")
        self.e.check()

    def test_historical_overrun_allows_buy_with_actual_available_fees(self):
        s = self.e.state
        s["fee_deficit_lamports"] = 1000
        s["fees_spent"] += 1000
        before = s["fees_available"]
        self.e.check()
        id = self.buy()
        self.assertIsNotNone(id)
        self.assertEqual(s["fees_available"], before - 20000)
        self.assertEqual(s["fee_deficit_lamports"], 1000)
        self.e.check()

    def test_fee_admission_deducts_paid_overrun_without_phantom_funds(self):
        s = self.e.state
        s["fees_spent"] += s["fees_available"] - 20000
        s["fees_available"] = 20000
        s["fee_deficit_lamports"] = 1
        s["fees_spent"] += 1
        self.e.check()
        self.assertEqual(self.e.available_fee_funds(), 19999)
        self.assertIsNone(self.buy())
        self.assertEqual(s["skips"]["fee_budget"], 1)

    def test_setup_admission_deducts_paid_overrun(self):
        id = self.buy()
        s = self.e.state
        s["fees_spent"] += s["fees_available"] - 1000
        s["fees_available"] = 1000
        s["fee_deficit_lamports"] = 1
        s["fees_spent"] += 1
        self.assertFalse(self.e.reserve_costs(id, 1000, "buy"))
        self.assertTrue(self.e.reserve_costs(id, 999, "buy"))
        self.e.check()

    def test_journal_failure_rolls_back_state_and_disables_entries(self):
        from unittest.mock import patch
        from zeta.execution.engine import JournalFailure

        cash_before = self.e.state["cash"]
        fees_before = self.e.state["fees_available"]
        with patch.object(self.ledger, "commit", side_effect=OSError("disk full")):
            with self.assertRaises(JournalFailure):
                self.buy("will-fail")
        self.assertFalse(self.e.entries_enabled)
        self.assertEqual(self.e.state["cash"], cash_before)
        self.assertEqual(self.e.state["fees_available"], fees_before)
        self.assertEqual(self.e.state["positions"], {})
        self.assertEqual(self.e.state["seen_signals"], {})
        self.e.check()

    def test_financial_invariants_enforced_under_python_optimized_mode(self):
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[3]
        script = (
            "import tempfile; from pathlib import Path; "
            "from zeta.execution.engine import Engine; "
            "from zeta.execution.ledger import Ledger; "
            "d = tempfile.TemporaryDirectory(); "
            "l = Ledger(Path(d.name) / 'l.sqlite'); "
            "e = Engine(l); e.initialize(300_000_000, 'w', 'paper'); "
            "e.state['cash'] += 1; "
            "raised = False\n"
            "try:\n    e.check()\nexcept AssertionError:\n    raised = True\n"
            "l.close(); d.cleanup(); "
            "raise SystemExit(0 if raised else 1)"
        )
        result = subprocess.run(
            [sys.executable, "-O", "-c", script],
            cwd=str(root),
            env={"PYTHONPATH": str(root)},
            check=False,
        )
        self.assertEqual(result.returncode, 0)
