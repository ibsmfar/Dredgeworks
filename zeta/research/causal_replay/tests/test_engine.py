import unittest
from dataclasses import replace
import numpy as np

from zeta.execution.causal_policy import Pool, Policy, buy, sell
from zeta.research.causal_replay.engine import simulate, Scenario, Impact


def tape(times, pools, valid=None):
    return dict(
        times=np.array(times),
        pools=np.array(pools, dtype=np.int64),
        valid=np.array(valid if valid is not None else [True] * len(times)),
        fx=100.0,
    )


DEEP = [10**12, 100 * 10**9, 0, 20, 5, 95, 0]
ROWS = [dict(mint="a", start=1000, end=2000)]


class ReplayTests(unittest.TestCase):
    def test_future_same_second_does_not_change_submission(self):
        a = tape([0, 0, 2, 400], [DEEP] * 4)
        thin = list(DEEP)
        thin[1] = 10**9
        b = tape([0, 0, 2, 400], [DEEP, thin, DEEP, DEEP])
        x = simulate(ROWS, [a], [(0, 0)])
        y = simulate(ROWS, [b], [(0, 0)])
        self.assertEqual(x["counts"]["submitted_buys"], 1)
        self.assertEqual(y["counts"]["submitted_buys"], 1)
        self.assertEqual(y["counts"]["filled_buys"], 1)
        self.assertTrue(y["complete"])
        self.assertEqual(y["records"][0]["origin"], 0)

    def test_arrival_slippage_failure_pays_fee(self):
        expensive = list(DEEP)
        expensive[1] *= 2
        t = tape([0, 0, 400], [DEEP, expensive, expensive])
        r = simulate(ROWS, [t], [(0, 0)])
        self.assertTrue(r["complete"])
        self.assertEqual(r["realized_lamports"], -10000)
        self.assertEqual(r["counts"]["failed_buys"], 1)

    def test_unknown_execution_is_not_free_cancellation(self):
        t = tape([0, 0, 400], [DEEP] * 3, [True, False, True])
        r = simulate(ROWS, [t], [(0, 0)])
        self.assertFalse(r["complete"])
        self.assertIsNone(r["net_usd_fixed_fx"])
        self.assertTrue(r["unresolved"])

    def test_timeout_does_not_require_future_swap(self):
        r = simulate(ROWS, [tape([0], [DEEP])], [(0, 0)])
        self.assertTrue(r["complete"])
        self.assertEqual(r["records"][0]["reason"], "timeout")
        self.assertAlmostEqual(
            r["records"][0]["exit_at"],
            1000 + Scenario().buy_delay + 300 + Scenario().sell_delay,
        )

    def test_failed_exit_retry_keeps_inventory_and_charges(self):
        r = simulate(
            ROWS, [tape([0], [DEEP])], [(0, 0)], scenario=Scenario(fail_first_sell=True)
        )
        self.assertTrue(r["complete"])
        self.assertEqual(r["counts"]["failed_sells"], 1)
        self.assertEqual(r["fees_lamports"], 30000)
        self.assertEqual(r["records"][0]["sell_attempts"], 2)
        self.assertEqual(r["realized_lamports"], r["records"][0]["net_lamports"])

    def test_failed_exit_never_disappears_at_retry_limit(self):
        r = simulate(
            ROWS,
            [tape([0], [DEEP])],
            [(0, 0)],
            scenario=Scenario(fail_first_sell=True, max_sell_attempts=1),
        )
        self.assertFalse(r["complete"])
        self.assertEqual(len(r["unresolved"]), 1)
        self.assertIsNone(r["net_usd_fixed_fx"])

    def test_pending_same_coin_blocks_more_entries(self):
        r = simulate(ROWS, [tape([0, 0, 1], [DEEP] * 3)], [(0, 0), (0, 1)])
        self.assertEqual(r["counts"]["skip_coin_pending"], 1)

    def test_net_liquidation_not_swap_average_trigger(self):
        p = Pool(*DEEP)
        tokens, spent, deposit = buy(p, 10**7)
        lot = dict(tokens=tokens, spent=spent, buy_fee=10000, entry_at=0)
        post = replace(p, base=p.base - tokens, quote=p.quote + deposit)
        self.assertIsNone(Policy().exit_reason(post, lot, 1, 10000))
        crash = replace(post, quote=post.quote // 2)
        self.assertEqual(Policy().exit_reason(crash, lot, 1, 10000), "lower")

    def test_locked_fee_reserves_cannot_be_sold(self):
        p = replace(Pool(*DEEP), locked_quote=100 * 10**9)
        with self.assertRaises(ValueError):
            sell(p, 10**9)

    def test_retained_fees_and_sweep_leave_effective_price_unchanged(self):
        # Official PumpSwap example: vault 110, retained fees .03, virtual -.03.
        from zeta.execution.causal_policy import marginal

        before = Pool(10**12, 110_000_000_000, -30_000_000, 20, 5, 95, 0, 30_000_000)
        after = replace(before, quote=109_970_000_000, virtual=0, locked_quote=0)
        self.assertTrue(before.valid())
        self.assertEqual(marginal(before), marginal(after))
        self.assertEqual(buy(before, 10**7), buy(after, 10**7))
        self.assertEqual(sell(before, 10**8), sell(after, 10**8))

    def test_own_fill_rechecks_other_open_lots_without_next_swap(self):
        first = [10**12, 100 * 10**9, 0, 0, 0, 0, 0]
        later = first.copy()
        later[1] += 30_000_000
        r = simulate(
            ROWS,
            [tape([0, 2], [first, later])],
            [(0, 0), (0, 1)],
            scenario=Scenario(fee=0),
            policy=Policy(upper=0.00025),
        )
        self.assertTrue(r["complete"])
        self.assertEqual(r["counts"]["filled_buys"], 2)
        first_lot = next(a for a in r["records"] if a["lot"] == 1)
        self.assertEqual(first_lot["reason"], "upper")
        self.assertLess(first_lot["exit_at"], 1010)

    def test_duplicate_signal_rejected(self):
        with self.assertRaises(ValueError):
            simulate(ROWS, [tape([0], [DEEP])], [(0, 0), (0, 0)])

    def test_persistent_stress_never_clips_impossible_reserves(self):
        w = Impact("persistent_delta_stress")
        w.observe(0, Pool(*DEEP))
        w.fill_buy(10**7)
        w.observe(1, Pool(1, 100 * 10**9, 0, 20, 5, 95, 0))
        self.assertIsNone(w.pool)
        self.assertEqual(w.invalid_states, 1)


if __name__ == "__main__":
    unittest.main()
