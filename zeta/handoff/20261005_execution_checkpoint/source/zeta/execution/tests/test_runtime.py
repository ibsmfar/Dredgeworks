import asyncio,tempfile,time,unittest
from pathlib import Path
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.config import Settings
from zeta.execution.runtime import Runtime
from zeta.execution.broker import actual_fill

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
 async def test_paper_entry_and_independent_timeout(self):
  with tempfile.TemporaryDirectory() as tmp:
   ledger=Ledger(Path(tmp)/'test.sqlite')
   try:
    e=Engine(ledger,Settings());e.initialize(300_000_000,'wallet','paper');e.entries_enabled=True
    r=Runtime(e,None,None,None,None,paper=True);r.fx=100.
    r.market.marks['mint']=(1000.,time.time())
    id=e.reserve_buy('signal','mint',100.,1000.,time.time())
    await r.trade(id,'buy');self.assertEqual(e.state['positions'][id]['state'],'OPEN')
    due=e.exits(e.state['positions'][id]['entry_at']+300,{})
    self.assertEqual(due,[id]);await r.trade(id,'sell')
    self.assertEqual(e.state['positions'][id]['state'],'CLOSED');e.check()
   finally:ledger.close()
 async def test_late_queued_buy_cancelled_without_fill(self):
  with tempfile.TemporaryDirectory() as tmp:
   ledger=Ledger(Path(tmp)/'test.sqlite')
   try:
    e=Engine(ledger);e.initialize(300_000_000,'wallet','paper');e.entries_enabled=True
    r=Runtime(e,None,None,None,None,paper=True);r.fx=100.;r.market.marks['mint']=(1000.,time.time())
    id=e.reserve_buy('signal','mint',100.,1000.,time.time());e.state['positions'][id]['signal_received_at']-=5
    await r.trade(id,'buy');self.assertEqual(e.state['cash'],100_000_000)
   finally:ledger.close()

class FillTests(unittest.TestCase):
 def tx(self):
  return {'version':0,'transaction':{'message':{'accountKeys':['wallet','ata'],'instructions':[]}},'blockTime':100,
   'meta':{'err':None,'fee':5000,'preBalances':[10000000,0],'postBalances':[4000000,995000],
    'preTokenBalances':[],'postTokenBalances':[{'owner':'wallet','mint':'mint','uiTokenAmount':{'amount':'100'}}]}}
 def test_fill_separates_rent_and_fee(self):
  f=actual_fill(self.tx(),'wallet','mint','buy');self.assertEqual(f['quote_lamports'],5000000);self.assertEqual(f['setup'],995000)
 def test_failed_attempt_is_not_fill(self):
  t=self.tx();t['meta']['err']={'InstructionError':[1,'error']}
  self.assertEqual(actual_fill(t,'wallet','mint','buy'),{'failed':True,'fee':5000})
