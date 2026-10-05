import tempfile,time,unittest,json
from pathlib import Path
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.config import Settings

class EngineTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'ledger.sqlite'
  self.ledger=Ledger(self.path);self.e=Engine(self.ledger,Settings(max_fee_lamports=10000,max_setup_lamports=100000))
  self.e.initialize(300_000_000,'test-wallet','paper');self.e.entries_enabled=True
 def tearDown(self):self.ledger.close();self.tmp.cleanup()
 def buy(self,signal='a'):
  return self.e.reserve_buy(signal,'mint',100.,1000.,10.,now=10.)
 def fillbuy(self,id,sig='sig'):
  self.e.prepared(id,'buy',sig,'wire',100,{});self.e.submitted(sig)
  self.e.fill(sig,5000,5_000_000,5000,0,10.,100.)
 def test_cap_includes_pending(self):
  ids=[self.buy(str(i)) for i in range(11)]
  self.assertEqual(sum(x is not None for x in ids),10);self.assertEqual(self.e.summary()['committed_usd'],5)
 def test_duplicate_signal_and_staleness(self):
  self.buy();self.assertIsNone(self.buy())
  self.assertIsNone(self.e.reserve_buy('old','mint',100.,1000.,10,now=12))
 def test_uncertain_buy_holds_funds_and_cannot_cancel(self):
  id=self.buy();self.e.prepared(id,'buy','sig','wire',100,{});self.e.unknown('sig')
  self.assertEqual(self.e.state['cash'],95_000_000)
  with self.assertRaises(ValueError):self.e.cancel_unsent(id)
  with self.assertRaises(ValueError):self.e.failed('sig')
 def test_timeout_without_market_events(self):
  id=self.buy();self.fillbuy(id)
  self.assertEqual(self.e.exits(310,{}),[id]);self.assertEqual(self.e.state['positions'][id]['exit_reason'],'timeout')
 def test_two_lots_cannot_double_sell(self):
  a=self.buy('a');b=self.buy('b');self.fillbuy(a,'a');self.fillbuy(b,'b')
  self.e.exits(11,{'mint':1300.})
  self.e.prepared(a,'sell','sell','wire',100,{})
  with self.assertRaises(ValueError):self.e.prepared(a,'sell','sell2','wire',100,{})
  self.e.fill('sell',5000,6_500_000,5000,0,12.,100.)
  self.e.fill('sell',5000,6_500_000,5000,0,12.,100.)
  self.assertEqual(self.e.state['positions'][b]['tokens'],5000)
  self.assertEqual(self.e.state['gross_pnl_lamports'],1_500_000)
 def test_failed_exit_stays_open(self):
  id=self.buy();self.fillbuy(id);self.e.exits(310,{})
  self.e.prepared(id,'sell','sell','wire',100,{});self.e.failed('sell',5000,True)
  self.assertEqual(self.e.state['positions'][id]['state'],'EXIT_REQUIRED')
  self.assertEqual(self.e.state['positions'][id]['tokens'],5000)
 def test_restart_does_not_expand_budget(self):
  id=self.buy();self.fillbuy(id);self.ledger.close();self.ledger=Ledger(self.path)
  e=Engine(self.ledger);e.initialize(900_000_000,'test-wallet','paper')
  self.assertFalse(e.entries_enabled);self.assertEqual(e.state['protected_lamports'],150_000_000)
  self.assertEqual(e.state['trading_initial'],100_000_000)
 def test_single_writer_lock(self):
  with self.assertRaises(RuntimeError):Ledger(self.path)
 def test_fee_budget_never_uses_protected_half(self):
  self.e.settings=Settings(max_fee_lamports=30_000_000,max_setup_lamports=1)
  self.assertIsNone(self.buy());self.assertEqual(self.e.state['cash'],100_000_000)
 def test_partial_buy_returns_unspent_cash(self):
  id=self.buy();self.e.prepared(id,'buy','sig','wire',100,{})
  self.e.fill('sig',5000,4_000_000,5000,10000,10.,100.)
  self.assertEqual(self.e.state['cash'],96_000_000);self.e.check()
 def test_full_bankroll_loss_no_negative_cash(self):
  for i in range(20):
   id=self.buy(str(i));self.fillbuy(id,str(i));self.e.exits(310,{})
   sig='sell'+str(i);self.e.prepared(id,'sell',sig,'wire',100,{})
   self.e.fill(sig,5000,0,5000,0,311.,100.)
  self.assertEqual(self.e.state['cash'],0)
  self.assertEqual(self.e.state['alerts'][-1]['reason'],'trading_bankroll_exhausted')
  self.assertIsNone(self.buy('after'))
