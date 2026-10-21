import unittest
from zeta.research.execution_aware_v2.pool import Pool,buy,sell,after_buy,SharedPool
from zeta.research.execution_aware_v2.pipeline import labels
import numpy as np


class Accounting(unittest.TestCase):
    def test_shared_lots_match_sequential_pool_cashflows(self):
        from dataclasses import replace
        initial=Pool(100000000,10000000,0,20,5,0,0)
        book=SharedPool(initial);reference=initial
        for name in ('a','b'):
            tokens,cost,deposit=buy(reference,1000000)
            self.assertEqual(book.buy(name,1000000),(tokens,cost,deposit))
            reference=after_buy(reference,tokens,deposit)
        for name in ('b','a'):
            tokens=book.lots[name]
            proceeds,debit=sell(reference,tokens)
            self.assertEqual(book.sell(name),(proceeds,debit))
            reference=replace(reference,base=reference.base+tokens,quote=reference.quote-debit)
            self.assertEqual(book.state(),reference)
        self.assertEqual(book.base_delta,0)
        self.assertGreater(book.quote_delta,0)  # LP fees remain in the pool.
        self.assertFalse(book.lots)

    def test_historical_update_keeps_all_own_trade_deltas(self):
        from dataclasses import replace
        p=Pool(100000000,10000000,0,20,5,0,0)
        book=SharedPool(p);book.buy('a',1000000);book.buy('b',1000000)
        delta=(book.base_delta,book.quote_delta)
        historical=replace(p,base=p.base+1000000,quote=p.quote-100000)
        book.update(historical)
        self.assertEqual((book.base_delta,book.quote_delta),delta)
        self.assertEqual(book.state().base,historical.base+delta[0])
        self.assertEqual(book.state().quote,historical.quote+delta[1])

    def test_unfillable_shared_exit_retains_lot_without_clipping(self):
        book=SharedPool(Pool(100000000,10000000,0,20,5,0,0))
        book.buy('a',1000000)
        before=(dict(book.lots),book.base_delta,book.quote_delta)
        book.update(Pool(1,10000000,0,20,5,0,0))
        with self.assertRaises(ValueError):book.sell('a')
        self.assertEqual((book.lots,book.base_delta,book.quote_delta),before)
        with self.assertRaises(ValueError):book.buy('a',1000000)

    def test_null_creator_advertised_rate_is_not_charged(self):
        from zeta.research.execution_aware_v2.pool import validate_event
        event=dict(event='SellEvent',pool_base_token_reserves=206900000000000,
                   pool_quote_token_reserves=67405853916,virtual_quote_reserves=17584505327,
                   base_amount_in=2946039714900,quote_amount_out=1193184174,
                   user_quote_amount_out=1181848924,lp_fee_basis_points=2,lp_fee=238637,
                   protocol_fee_basis_points=93,protocol_fee=11096613,
                   coin_creator='1'*32,coin_creator_fee_basis_points=30,coin_creator_fee=0,
                   cashback_fee_basis_points=0,cashback=0)
        self.assertEqual(validate_event(event).creator,0)

    def test_thin_pool_round_trip_includes_own_buy(self):
        p=Pool(100000000,1500000,0,20,5,0,0)
        tokens,cost,deposit=buy(p,1000000)
        corrected,_=sell(after_buy(p,tokens,deposit),tokens)
        incorrect,_=sell(p,tokens)
        self.assertGreater(corrected/cost,.99)
        self.assertLess(incorrect/cost,.6)

    def test_two_same_pool_lots_preserve_inventory(self):
        p=Pool(100000000,10000000,0,20,5,0,0)
        a,_,aq=buy(p,1000000);p1=after_buy(p,a,aq)
        b,_,bq=buy(p1,1000000);p2=after_buy(p1,b,bq)
        out,debit=sell(p2,a)
        from dataclasses import replace
        p3=replace(p2,base=p2.base+a,quote=p2.quote-debit)
        out2,_=sell(p3,b)
        self.assertGreater(out+out2,1980000)

    def test_virtual_liquidity_does_not_create_cash(self):
        with self.assertRaises(ValueError):sell(Pool(1000000,0,10000000,0,0,0,0),1000000)

    def test_delayed_exit_prices_collapse_and_clock_timeout(self):
        states=[Pool(100000000,100000000,0,0,0,0,0),Pool(100000000,85000000,0,0,0,0,0),Pool(100000000,50000000,0,0,0,0,0)]
        result=labels(np.array([0]),np.array([0]),np.array([0,1,2]),states,np.array([0,2,3]),np.array([1,.85,.5]),1000000,dict(buy=.5,sell=1.4),-.10,500)
        self.assertEqual(result['outcome'][0],-1)
        self.assertAlmostEqual(result['exit_at'][0],3.4)
        self.assertLess(result['net_return'][0],-.45)
        timeout=labels(np.array([0]),np.array([0]),np.array([0]),[states[0]],np.array([0]),np.array([1.]),1000000,dict(buy=.5,sell=.9),-.10,500)
        self.assertEqual(timeout['outcome'][0],0)
        self.assertAlmostEqual(timeout['exit_at'][0],301.4)

    def test_unknown_state_is_not_fictional_loss(self):
        result=labels(np.array([0]),np.array([0]),np.array([0]),[None],np.array([0]),np.array([1.]),1000000,dict(buy=.5,sell=.9),-.10,500)
        self.assertEqual(result['status'][0],3)
        self.assertTrue(np.isnan(result['net_return'][0]))


if __name__=='__main__':unittest.main()
