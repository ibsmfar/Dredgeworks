import unittest
from rl_trader.entry_sampling_compare import summarize


class ReportTests(unittest.TestCase):
    def test_signed_drawdown_and_tail_counts(self):
        rows=[]
        for ret,dd in [(0.2,-.1),(-.6,-.7),(-.95,-.99),(2.,-.4)]:
            rows.append(dict(return_=ret,log_return=0.,paper_trade_count=2,
                             maximum_drawdown=dd,traded_usd=100.,
                             terminal_inventory_mark_only=False,terminal_cash_usd=100.))
        result=summarize(rows)
        self.assertEqual(result['worst_drawdown'],-.99)
        self.assertEqual(result['losses_over_50pct'],2)
        self.assertEqual(result['losses_over_90pct'],1)
        self.assertEqual(result['fills'],8)
        self.assertAlmostEqual(result['mean_without_best_two'],-.775)


if __name__=='__main__':
    unittest.main()
