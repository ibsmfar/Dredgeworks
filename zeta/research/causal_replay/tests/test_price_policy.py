import unittest
from dataclasses import asdict, replace
from zeta.execution.causal_policy import Pool
from zeta.research.causal_replay.price_policy import PriceBarrierPolicy
from zeta.research.causal_replay.audit import audit_records
from zeta.research.causal_replay.engine import simulate, Scenario
from test_engine import tape, DEEP, ROWS


class PricePolicyTests(unittest.TestCase):
    def test_exact_barriers_ignore_exit_cost(self):
        p = Pool(*DEEP)
        lot = dict(entry_at=0, entry_pool_after=asdict(p))
        policy = PriceBarrierPolicy()
        self.assertIsNone(policy.exit_reason(p, lot, 1, 10**12))
        self.assertEqual(
            policy.exit_reason(replace(p, quote=p.quote * 12 // 10), lot, 1, 10**12),
            "upper",
        )
        self.assertEqual(
            policy.exit_reason(replace(p, quote=p.quote * 9 // 10), lot, 1, 0), "lower"
        )
        self.assertEqual(policy.exit_reason(p, lot, 300, 0), "timeout")

    def test_anchor_is_after_own_buy_and_independent_cash_audit(self):
        result = simulate(
            ROWS, [tape([0], [DEEP])], [(0, 0)], policy=PriceBarrierPolicy()
        )
        r = result["records"][0]
        self.assertEqual(r["reason"], "timeout")
        self.assertGreater(
            r["entry_pool_after"]["quote"], r["entry_pool_before"]["quote"]
        )
        self.assertLess(r["net_lamports"], 0)
        self.assertTrue(audit_records(result, Scenario())["passed"])
