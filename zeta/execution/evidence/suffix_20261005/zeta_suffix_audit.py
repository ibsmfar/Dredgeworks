import asyncio,json,ssl,base64,hashlib,certifi,aiohttp,sys
from pathlib import Path
from zeta.execution.transport import RPC
from zeta.execution.config import api_key
from zeta.execution.base58 import b58decode
from zeta.execution.pump_events import PROGRAM,EVENT_CPI_PREFIX,decode_event
async def main():
 samples=[]
 for p in sorted(Path('zeta/execution/evidence').glob('paper_*/public_samples.json')):
  for e in json.loads(p.read_text()):
   tx=e['transaction']
   for g in tx['meta'].get('innerInstructions',[]) or []:
    for ix in g['instructions']:
     if ix.get('programId')!=PROGRAM or not ix.get('data'):continue
     b=b58decode(ix['data'])
     if not b.startswith(EVENT_CPI_PREFIX):continue
     b=b[8:]
     try:d=decode_event(b[:-8]) if len(b) in (489,504,441) else None
     except ValueError:continue
     if d and d['event'] in ('BuyEvent','SellEvent'):samples.append(d['pool'])
 pools=list(dict.fromkeys(samples))[:8]
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=20)) as s:
  rpc=RPC(s,api_key());a=await rpc.call('getMultipleAccounts',[pools,{'encoding':'base64','commitment':'finalized'}]);slot=a['context']['slot'];results=[]
  for pool,account in zip(pools,a['value']):
   if not account:continue
   raw=base64.b64decode(account['data'][0]);creator=int.from_bytes(raw[279:287],'little')
   r=await rpc.call('getTransactionsForAddress',[pool,{'encoding':'jsonParsed','commitment':'finalized','transactionDetails':'full','sortOrder':'desc','limit':10,'maxSupportedTransactionVersion':1,'minContextSlot':slot,'filters':{'slot':{'lte':slot},'status':'succeeded'}}])
   found=[]
   for tx in r['data']:
    for group in tx['meta'].get('innerInstructions',[]) or []:
     for ix in group['instructions']:
      if ix.get('programId')!=PROGRAM or not ix.get('data'):continue
      b=b58decode(ix['data'])
      if not b.startswith(EVENT_CPI_PREFIX):continue
      raw_event=b[8:]
      try:d=decode_event(raw_event[:-8])
      except ValueError:continue
      if d and d.get('pool')==pool and d['event'] in ('BuyEvent','SellEvent'):
       found.append({'signature':tx['transaction']['signatures'][0],'slot':tx['slot'],'index':tx.get('transactionIndex'),'event':d,'tail_u64':int.from_bytes(raw_event[-8:],'little'),'raw_base64':base64.b64encode(raw_event).decode()})
    if found:break
   result={'pool':pool,'context_slot':slot,'creator_fees_at_279':creator,'account_base64':account['data'][0],'owner':account['owner'],'latest_swap_events':found}
   results.append(result);print(pool,'creator',creator,'tails',[f['tail_u64'] for f in found],flush=True)
  out=Path('zeta/execution/evidence/suffix_20261005');out.mkdir(exist_ok=True)
  (out/'account_event_comparison.json').write_text(json.dumps(results,indent=2)+'\n')
asyncio.run(main())
