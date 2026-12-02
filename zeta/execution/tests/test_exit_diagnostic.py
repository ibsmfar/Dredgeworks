import unittest
from unittest.mock import patch
from zeta.execution.exit_diagnostic import Experiment, ReadRPC, FEE


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.e = Experiment({"entry": 1, "exit": 1})
        self.e.propose("a", "m", "p", 100, 0, 1)

    def step(self, at, mark=1, out=10000000, requested=None):
        with patch("zeta.execution.exit_diagnostic.quote", return_value=out):
            self.e.step(
                at,
                {"m": (mark, at)},
                {
                    "p": {
                        "requested_at": at if requested is None else requested,
                        "observed_at": at,
                        "pricing": [],
                    }
                },
            )

    def enter(self):
        self.step(0)
        self.step(1)
        return self.e.lots[0]

    def test_same_entry_and_first_fresh_quote_then_delayed_exit(self):
        p = self.enter()
        self.assertEqual(len(p["policies"]), 4)
        self.step(2, 0.8, 8000000, 1.9)
        self.assertNotIn("first_quote", p["policies"]["baseline"])
        self.step(2.2, 0.8, 7900000)
        self.assertAlmostEqual(p["policies"]["baseline"]["first_quote_return"], -0.21)
        self.assertNotIn("exit_at", p["policies"]["baseline"])
        self.step(3.1, 0.8, 7800000)
        self.assertEqual(p["policies"]["baseline"]["proceeds"], 7800000)
        self.assertAlmostEqual(
            p["policies"]["baseline"]["net_sol"], (7800000 - 10000000 - 2 * FEE) / 1e9
        )

    def test_early_stop_counts_missed_recovery(self):
        p = self.enter()
        self.step(2, 0.94, 9400000)
        self.step(3, 0.94, 9400000)
        self.assertIn("exit_at", p["policies"]["early_stop"])
        self.assertNotIn("trigger_at", p["policies"]["baseline"])
        self.step(4, 1.25, 12500000)
        self.assertAlmostEqual(
            p["policies"]["early_stop"]["post_exit_best_return"], 0.25
        )

    def test_long_timeout_can_exit_after_600_seconds(self):
        p = self.enter()
        self.step(601, 1, 10000000)
        self.step(602.1, 1, 10000000)
        self.assertIn("exit_at", p["policies"]["longer_winner"])

    def test_stale_snapshot_never_fills(self):
        self.step(0)
        self.step(3, requested=0)
        self.assertEqual(self.e.lots[0]["state"], "entry")

    def test_common_cap_and_no_duplicate_signal(self):
        for i in range(30):
            self.e.propose(str(i), "m", "p", 100, 0, 1)
        self.e.propose("a", "m", "p", 100, 0, 1)
        self.assertEqual(len(self.e.lots), 23)


class ReadOnlyTests(unittest.IsolatedAsyncioTestCase):
    async def test_rpc_cannot_send(self):
        rpc = ReadRPC(None, "not-a-secret")
        with self.assertRaises(ValueError):
            await rpc.call("sendTransaction", ["never"])
