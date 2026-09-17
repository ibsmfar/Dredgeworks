import math
import unittest
from rl_trader.fresh_validation_score import summarize


class FrozenSummaryTests(unittest.TestCase):
    def test_log_return_and_top_two_are_not_arithmetic_compounding(self):
        rows=[dict(return_=r,log_return=math.log1p(r),maximum_drawdown=-.5,
                   paper_trade_count=2,mean_target_exposure=.25,
                   terminal_inventory_mark_only=False) for r in [-.5,0.,1.,3.]]
        for r in rows: r['return']=r.pop('return_')
        summary=summarize(rows)
        self.assertAlmostEqual(summary['mean_return'],.875)
        self.assertAlmostEqual(summary['mean_log_return'],math.log(4)/4)
        self.assertAlmostEqual(summary['without_best_two_mean_return'],-.25)
        self.assertEqual((summary['positive'],summary['negative'],summary['flat']),(2,1,1))
        self.assertEqual(summary['fills'],8)
