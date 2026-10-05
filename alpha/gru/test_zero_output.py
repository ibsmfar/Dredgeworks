from dataclasses import replace
import unittest
import torch
from .features import TrackedContext,Standardizer
from .test_setup import swap
from .test_trial import config
from .trial import inspect,chunks
from .model import AlphaGRU
from .runtime import CoinSession


class ZeroOutputTests(unittest.TestCase):
    def test_hold_only_price_and_preserve_its_time(self):
        c=TrackedContext(100,1)
        c.update(swap())
        c.update(swap(1,2,token_amount=1))
        c.update(swap(2,1,token_amount=1))
        row=c.update(swap(3,0,buy=False,token_amount=2,quote_reserve_after=.0217))
        self.assertEqual(row['price_change'],0)
        self.assertEqual(row['return_since_start'],0)
        self.assertEqual(row['drawdown'],-.5)
        self.assertEqual(row['cumulative_usd'],4)
        self.assertEqual(row['buy_direction'],0)
        self.assertEqual(row['age_seconds'],3)
        self.assertEqual(c.previous_time,103)
        self.assertEqual(c.previous_price_time,102)
        self.assertTrue(torch.isfinite(Standardizer().encode(row)).all())

    def test_no_positive_history_still_fails(self):
        with self.assertRaisesRegex(ValueError,'before first positive price'):
            TrackedContext(100,1).update(swap(0,0,buy=False,token_amount=1))

    def test_zero_sale_does_not_refresh_endpoint_or_gain_label(self):
        def factory():
            for i,t in enumerate([100,390,400,450,700]):
                zero=i==2
                yield [swap(i,0 if zero else 1,buy=not zero,token_amount=1,timestamp=t)]
        cfg=config(max_chunk_swaps=8)
        tape,audit=inspect(factory,100,1,1100,cfg)
        self.assertNotIn(400,tape.times)
        self.assertEqual(audit['swaps'],5)
        self.assertEqual(audit['unpriced_transactions'],1)
        self.assertEqual(tape.target(100,1,5),(None,'stale'))
        self.assertEqual(tape.target(100,1,10),(2,'valid'))
        labels=torch.cat([y for _,y,_ in chunks(factory,100,1,tape,cfg)])
        self.assertEqual(labels[2].item(),-100)

    def test_runtime_keeps_context_but_withholds_forecast(self):
        s=CoinSession(AlphaGRU().eval(),100,1)
        self.assertIsNotNone(s.observe_transaction([swap()],complete=True))
        before=s.hidden.clone()
        self.assertIsNone(s.observe_transaction([swap(1,0,buy=False,token_amount=1)],complete=True))
        self.assertEqual(s.tracked.previous_time,101)
        self.assertEqual(s.tracked.previous_price_time,100)
        self.assertFalse(torch.equal(before,s.hidden))
        self.assertIsNotNone(s.observe_transaction([swap(2)],complete=True))


if __name__=='__main__': unittest.main()
