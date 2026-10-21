"""Disposable-key, temporary-ledger benchmark; never sends to a real RPC."""
import asyncio,base64,json,math,tempfile,time,sys
from pathlib import Path
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction
from zeta.execution.tests.test_prepared_pumpswap import PreparedTests
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.runtime import Runtime
from zeta.execution.config import Settings,PILOT_LIMITS
from zeta.execution.direct_pumpswap import associated,pda

async def main():
 history=int(sys.argv[1]) if len(sys.argv)>1 else 0
 fixture=PreparedTests();fixture.setUp();await fixture.ready();b=fixture.b
 k=Keypair();b.keypair=k;b.owner=str(k.pubkey())
 c=b.prepared_pools[fixture.p['pool']]
 c['destination']=associated(b.owner,fixture.p['mint'],c['program']);c['volume']=pda(b'user_volume_accumulator',b.owner)
 b.known_accounts.update((c['destination'],c['volume']))
 b.settings=Settings(position_usd=1,cap_usd=23,max_positions=23,**PILOT_LIMITS)
 async def submit(wire):
  tx=VersionedTransaction.from_bytes(base64.b64decode(wire));assert all(tx.verify_with_results())
  await asyncio.sleep(.05);return str(tx.signatures[0])
 b.submit=submit;records=[]
 with tempfile.TemporaryDirectory() as tmp:
  l=Ledger(Path(tmp)/'ledger.sqlite');e=Engine(l,b.settings)
  e.initialize(300_000_000,b.owner,'paper');e.apply_wallet23_plan(300_000_000,100);e.entries_enabled=True
  if history:
   seed=e.reserve_buy('seed',fixture.p['mint'],100,1000,time.time());e.cancel_unsent(seed,'benchmark')
   template=e.state['positions'][seed]
   for i in range(history):
    id='historical-'+str(i);e.state['positions'][id]=dict(template,id=id,signal=id)
   e._save('benchmark_history',{'completed_positions':history})
  r=Runtime(e,None,b,None,None,paper=False);r.fx=100
  async def reconcile(sig):e.failed(sig,proven=True)
  r.reconcile_one=reconcile
  for side in ('buy','sell'):
   ids=[]
   for i in range(23):
    id=e.reserve_buy(side+str(i),fixture.p['mint'],100,1000,time.time());p=e.state['positions'][id]
    p['pool']=fixture.p['pool'];ids.append(id)
    if side=='sell':
     e.prepared(id,'buy','fixture-'+id,'',100,{})
     e.fill('fixture-'+id,1234567,p['cost_lamports'],10000,0,time.time(),100)
     p['entry_at']=time.time()-301
   if side=='sell':e.exits(time.time(),{})
   await asyncio.gather(*(r.trade(id,side) for id in ids))
   rows=[json.loads(x[0]) for x in l.db.execute("select data from events where kind='dispatch_latency'") if json.loads(x[0])['side']==side]
   data={}
   for metric in ('trigger_to_send_seconds','trigger_to_rpc_acceptance_seconds','local_build_sign_seconds'):
    values=sorted(x[metric] for x in rows);assert min(values)>=0
    data[metric]={'median':values[len(values)//2],'p95':values[math.ceil(.95*len(values))-1],'max':max(values)}
   records.append({'side':side,'orders':len(rows),'metrics':data})
  l.close()
 out={'scope':'Offline disposable keys, real temporary WAL/FULL ledger, 23 concurrent orders per side, mocked 50ms submission. No funded wallet or real sends. Excludes network feed/model and real chain landing.','completed_history_records':history,'results':records,'dispatch_rpc_reads':0,'per_order_simulations':0}
 name='offline_benchmark_with_history.json' if history else 'offline_benchmark.json'
 Path(__file__).with_name(name).write_text(json.dumps(out,indent=2)+'\n')
 print(json.dumps(out))
asyncio.run(main())
