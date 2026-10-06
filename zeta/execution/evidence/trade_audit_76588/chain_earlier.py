"""Bounded read-only chain reconstruction. Saves decoded public events only."""
import asyncio,json,ssl
from pathlib import Path
import aiohttp,certifi
from zeta.execution.config import api_key
from zeta.execution.transport import RPC
from zeta.execution.pump_events import transaction_events
POOL='GzMpJo8k86a8PSts6vTWAGb2PPe8TWbqiVbPEbdGBHCQ'
SELL='29m15MnPSMATw62thcZWprRYJEq4Se4saxKiBo6LDW8NBEJ4AcsKBUCtgqUpWq4QE85an3xhDPzjjM3JbASNSKwf'
async def main():
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=15)) as s:
  rpc=RPC(s,api_key());signatures=await rpc.call('getSignaturesForAddress',[POOL,{'before':json.loads(Path(__file__).with_name('signatures_older.json').read_text())[-1]['signature'],'limit':1000,'commitment':'confirmed'}]);out=[]
  Path(__file__).with_name('signatures_earlier.json').write_text(json.dumps(signatures))
  for a in reversed(signatures[::50]):
   if a['err'] is not None:continue
   tx=await rpc.transaction(a['signature'])
   if tx:out.append({'signature':a['signature'],'slot':tx['slot'],'blockTime':tx['blockTime'],'events':transaction_events(tx)})
  Path(__file__).with_name('chain_sample_earlier.json').write_text(json.dumps(out,indent=2)+'\n')
  print('decoded_transactions',len(out))
  for tx in out:
   for e in tx['events']:
    if e.get('pool')==POOL and e['event'] in ('BuyEvent','SellEvent'):
     buy=e['event']=='BuyEvent';amount=e['base_amount_out' if buy else 'base_amount_in'];q=e['quote_amount_in' if buy else 'quote_amount_out']
     print(tx['slot'],tx['blockTime'],e['event'],round(q/amount/.0031597918490346767-1,5),round(amount/1e6,2),tx['signature'][:12])
if __name__=='__main__':
 try:asyncio.run(main())
 except Exception as e:print(type(e).__name__);raise SystemExit(1)
