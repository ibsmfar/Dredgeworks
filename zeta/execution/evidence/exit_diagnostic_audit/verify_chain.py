import asyncio,json,ssl
from pathlib import Path
import aiohttp,certifi
from zeta.execution.config import api_key
from zeta.execution.transport import RPC
from zeta.execution.pump_events import transaction_events
async def main():
 folder=Path(__file__).parent;selection=json.loads((folder/'selected.json').read_text());pools={x['pool'] for x in selection['lots']};out=[]
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=30)) as s:
  rpc=RPC(s,api_key())
  for slot in [453802198,453802199,453802200,453802201,453802205,453799773,453799775,453799779,453796791,453796792,453796796]:
   try:b=await rpc.call('getBlock',[slot,{'encoding':'jsonParsed','transactionDetails':'full','rewards':False,'maxSupportedTransactionVersion':1}])
   except Exception:out.append({'slot':slot,'error':'block_unavailable'});continue
   for index,tx in enumerate(b['transactions']):
    if tx.get('meta',{}).get('err') is not None:continue
    keys=tx['transaction']['message']['accountKeys'];touched=pools & {k['pubkey'] if isinstance(k,dict) else k for k in keys}
    if not touched:continue
    try:events=[e for e in transaction_events(tx) if e.get('pool') in touched]
    except Exception:events=[]
    out.append({'slot':slot,'index':index,'time':b['blockTime'],'signature':tx['transaction']['signatures'][0],'events':events})
 (folder/'chain_events.json').write_text(json.dumps(out,indent=2)+'\n');print('saved_records',len(out),'block_errors',sum('error' in x for x in out))
if __name__=='__main__':asyncio.run(main())
