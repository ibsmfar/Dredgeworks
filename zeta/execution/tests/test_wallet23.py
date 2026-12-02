import tempfile, time, unittest
from pathlib import Path
from zeta.execution.config import Settings, PILOT_LIMITS
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.shadow import Book


class Wallet23Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.tmp.name) / "ledger.sqlite")
        self.settings = Settings(
            position_usd=1, cap_usd=23, max_positions=23, **PILOT_LIMITS
        )
        self.e = Engine(self.ledger, self.settings)
        self.e.initialize(250_000_000, "test", "paper")

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def test_allocation_cap_and_restart_do_not_top_up(self):
        self.e.apply_wallet23_plan(250_000_000, 100)
        self.assertEqual(self.e.state["cash"], 230_000_000)
        self.assertEqual(self.e.available_fee_funds(), 20_000_000)
        self.assertEqual(self.e.state["protected_lamports"], 0)
        self.e.entries_enabled = True
        ids = [
            self.e.reserve_buy(str(i), "mint", 100, 1000, 10, now=10) for i in range(24)
        ]
        self.assertEqual(sum(x is not None for x in ids), 23)
        self.assertEqual(self.e.summary()["committed_usd"], 23)
        before = self.e.state["cash"]
        self.e.apply_wallet23_plan(500_000_000, 50)
        self.assertEqual(self.e.state["cash"], before)
        self.e.check()

    def test_existing_positions_prevent_reallocation(self):
        self.e.entries_enabled = True
        self.e.reserve_buy("a", "mint", 100, 1000, 10, now=10)
        with self.assertRaisesRegex(ValueError, "flat"):
            self.e.apply_wallet23_plan(250_000_000, 100)

    def test_insufficient_balance_rejected_without_mutation(self):
        before = dict(self.e.state)
        with self.assertRaises(ValueError):
            self.e.apply_wallet23_plan(230_000_001, 100)
        self.assertEqual(self.e.state, before)

    def test_historical_costs_preserved_and_reconciled(self):
        s = self.e.state
        s["fees_available"] -= 1000
        s["fees_spent"] += 1000
        self.e.apply_wallet23_plan(249_999_000, 100)
        self.assertEqual(s["fees_spent"], 1000)
        self.assertEqual(s["fees_available"], 19_999_000)
        self.e.check()

    def test_paper_one_dollar_size_and_pending_cap(self):
        b = Book(
            23,
            100,
            300,
            {"build_seconds": 0.4, "buy": [0.8], "sell": [0.8]},
            position_usd=1,
        )
        for i in range(24):
            b.signal(
                {"signal": str(i), "mint": "mint", "pool": "pool", "at": 0, "fx": 100},
                0,
            )
        self.assertEqual(len(b.active()), 23)
        self.assertTrue(all(p["cost"] == 10_000_000 for p in b.active()))
