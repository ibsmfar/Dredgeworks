import asyncio,sqlite3,json,ssl,time,certifi,aiohttp
from pathlib import Path
from zeta.execution.config import api_key
from zeta.execution.transport import RPC
async def main():
 p=Path('zeta/execution/runtime/live/ledger.sqlite');c=sqlite3.connect('file:'+str(p.resolve())+'?mode=ro',uri=True);s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);c.close();sigs=list(s['attempts'])
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=15)) as session:
  rpc=RPC(session,api_key());status,height,balance=await asyncio.gather(rpc.call('getSignatureStatuses',[sigs,{'searchTransactionHistory':True}]),rpc.call('getBlockHeight',[{'commitment':'finalized'}]),rpc.call('getBalance',[s['wallet'],{'commitment':'confirmed'}]))
  rows=[]
  for sig,st in zip(sigs,status['value']):
   rows.append({'signature':sig,'side':s['attempts'][sig]['side'],'status':st,'last_valid_height':s['attempts'][sig]['last_valid_height']})
   if st and st.get('confirmationStatus') in ('confirmed','finalized'):
    target=Path('zeta/execution/evidence/live_observation_20261005')/(sig+'.json')
    if not target.exists():target.write_text(json.dumps(await rpc.transaction(sig))+'\n')
 result={'at':time.time(),'finalized_height':height,'confirmed_balance_lamports':balance['value'],'attempts':rows}
 with Path('zeta/execution/evidence/live_observation_20261005/chain_checks.jsonl').open('a') as f:f.write(json.dumps(result)+'\n')
 print(json.dumps({'at':result['at'],'confirmed_balance_lamports':result['confirmed_balance_lamports'],'attempts_checked':len(rows),'failed_onchain':[r for r in rows if r['status'] and r['status'].get('err')],'missing_status':[r['signature'] for r in rows if r['status'] is None]},indent=2))
asyncio.run(main())
