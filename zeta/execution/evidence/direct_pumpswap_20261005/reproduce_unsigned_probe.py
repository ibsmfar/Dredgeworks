import asyncio,json,sqlite3,ssl,certifi,aiohttp,time
from pathlib import Path
from types import SimpleNamespace
from solders.pubkey import Pubkey
from zeta.execution.config import api_key,Settings,PILOT_LIMITS
from zeta.execution.transport import RPC
from zeta.execution.direct_pumpswap import DirectPumpSwapBroker
async def main():
 c=sqlite3.connect('file:zeta/execution/runtime/live/ledger.sqlite?mode=ro',uri=True);s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);c.close()
 folder=Path('zeta/execution/evidence/direct_pumpswap_20261005');folder.mkdir(exist_ok=True)
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=15)) as ses:
  class Capture(RPC):
   async def call(self,method,params):
    result=await super().call(method,params)
    if method=='getMultipleAccounts':
     for address,account in zip(params[0],result['value']):
      (folder/(address+'.json')).write_text(json.dumps(account))
    if method=='simulateTransaction':
     (folder/('simulation_'+str(time.time_ns())+'.json')).write_text(json.dumps(result,indent=2))
    return result
  rpc=Capture(ses,api_key());broker=DirectPumpSwapBroker(ses,rpc,SimpleNamespace(pubkey=lambda:Pubkey.from_string(s['wallet'])),None,Settings(**PILOT_LIMITS))
  print('fx',await broker.fx());seen=set();results=[]
  for p in reversed(list(s['positions'].values())):
   if p.get('tokens',0)<=0 or p['state']=='CLOSED' or p['mint'] in seen:continue
   seen.add(p['mint'])
   for side in ('buy','sell'):
    try:
     started=time.time();b=await broker.build_unsigned(p,side)
     r={'mint':p['mint'],'side':side,'ok':True,'seconds':time.time()-started,'simulation':b['simulation'],'quote':b['quote']}
     if side=='buy' and p['mint']=='CVRJCPkfDs6nAhvVGm94e89AMk8U9N16hyq8uBcKpump':
      from zeta.execution.direct_pumpswap import decode,GLOBAL,FEES,PROGRAM,SYSTEM,TOKEN,TOKEN22,WSOL,associated
      pd=decode(json.loads((folder/(p['pool']+'.json')).read_text()),'Pool',PROGRAM);g=decode(json.loads((folder/(GLOBAL+'.json')).read_text()),'GlobalConfig',PROGRAM);recipient=next(x for x in g['buyback_fee_recipients'] if x!=SYSTEM)
      addresses=[p['pool'],GLOBAL,FEES,p['mint'],pd['pool_base_token_account'],pd['pool_quote_token_account'],s['wallet'],associated(s['wallet'],p['mint'],TOKEN22),associated(s['wallet'],WSOL,TOKEN),associated(recipient,WSOL,TOKEN)]
      fixture={'owner':s['wallet'],'position':{k:p[k] for k in ('pool','mint','cost_lamports','protected_lamports')},'expected_output':b['simulation']['received_tokens'],'accounts':{a:json.loads((folder/(a+'.json')).read_text()) for a in addresses}}
      if b['simulation']['received_tokens']==b['quote']['expected_output']:
       Path('zeta/execution/tests/fixtures/direct_pumpswap.json').write_text(json.dumps(fixture,indent=2)+'\n')
     (folder/(side+'_'+p['mint']+'_unsigned.json')).write_text(json.dumps({k:v for k,v in b.items() if k!='message'},indent=2))
    except Exception as e:r={'mint':p['mint'],'side':side,'ok':False,'stage':getattr(e,'stage',None),'type':type(e).__name__,'reason':getattr(e,'reason',None),'instruction_error':getattr(e,'instruction_error',None)}
    print(json.dumps(r));results.append(r)
   if len(seen)>=3:break
  (folder/'probe_results.json').write_text(json.dumps(results,indent=2))
asyncio.run(main())
