import unittest
from zeta.research.execution_aware_v2.cash import CashBook


class CashAccounting(unittest.TestCase):
    def test_pending_orders_consume_cash_and_acquisition_capacity(self):
        b=CashBook(1000,2000000)
        self.assertEqual(b.reserve('a',400,1000000,10,10,50),'admitted')
        self.assertEqual(b.available,530)
        self.assertEqual(b.reserve('b',400,1000000,10,10,50),'admitted')
        self.assertEqual(b.reserve('c',1,1000000,0,0,0),'capacity')
        b.cancel('a')
        self.assertEqual(b.available,530)
        self.assertTrue(b.reconcile())

    def test_setup_is_cash_constraint_not_pnl_and_refund_is_not_profit(self):
        b=CashBook(1000,1000000)
        b.reserve('a',400,1000000,10,10,50)
        b.resolve_buy('a',filled=True,spent=398,setup_paid=50)
        self.assertEqual(b.available,532)
        self.assertTrue(b.reconcile())
        b.resolve_sell('a',filled=True,proceeds=450,fee=10)
        self.assertEqual(b.realized,32)
        self.assertEqual(b.cash,982)
        self.assertTrue(b.reconcile())
        b.refund_deposit(50)
        self.assertEqual(b.cash,1032)
        self.assertEqual(b.realized,32)
        self.assertTrue(b.reconcile())

    def test_failed_buy_cost_and_unsent_cancel_are_different(self):
        b=CashBook(1000,1000000)
        b.reserve('a',400,1000000,10,10,50);b.cancel('a')
        self.assertEqual(b.cash,1000)
        b.reserve('b',400,1000000,10,10,50)
        b.resolve_buy('b',filled=False)
        self.assertEqual((b.cash,b.realized,b.deposits),(990,-10,0))
        self.assertEqual(b.committed_capacity,0)
        self.assertTrue(b.reconcile())

    def test_failed_exit_retains_inventory_capacity_and_each_fee(self):
        b=CashBook(1000,1000000)
        b.reserve('a',400,1000000,10,10,0)
        b.resolve_buy('a',filled=True,spent=400)
        b.resolve_sell('a',filled=False,fee=10)
        self.assertEqual(b.committed_capacity,1000000)
        self.assertTrue(b.reconcile())
        b.resolve_sell('a',filled=True,proceeds=350,fee=10)
        self.assertEqual((b.realized,b.fees),(-80,30))
        self.assertTrue(b.reconcile())

    def test_cash_denial_and_invalid_fill_do_not_mutate_ledger(self):
        b=CashBook(400,1000000)
        self.assertEqual(b.reserve('a',400,1000000,10,10,0),'cash')
        b.reserve('b',350,1000000,10,10,0)
        with self.assertRaises(ValueError):b.resolve_buy('b',filled=True,spent=0)
        self.assertEqual(b.cash,400)
        self.assertEqual(b.lots['b'].state,'pending')
        self.assertTrue(b.reconcile())
