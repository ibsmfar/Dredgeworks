import asyncio,ssl,json,base64,certifi,aiohttp
from pathlib import Path
from zeta.execution.transport import RPC
from zeta.execution.config import api_key
from zeta.execution.base58 import b58decode
from zeta.execution.pump_events import PROGRAM,decode_event,EVENT_CPI_PREFIX
async def main():
 out=Path('zeta/execution/evidence/suffix_20261005');prior=json.loads((out/'account_event_comparison.json').read_text());saved=[];summary=[]
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=20)) as s:
  rpc=RPC(s,api_key())
  for p in prior:
   r=await rpc.call('getTransactionsForAddress',[p['pool'],{'encoding':'jsonParsed','commitment':'finalized','transactionDetails':'full','sortOrder':'desc','limit':20,'maxSupportedTransactionVersion':1,'minContextSlot':p['context_slot'],'filters':{'slot':{'lte':p['context_slot']},'status':'succeeded'}}])
   for tx in r['data']:
    ev=[];instructions=[]
    allix=tx['transaction']['message']['instructions']+[i for g in tx['meta'].get('innerInstructions',[]) or [] for i in g['instructions']]
    for ix in allix:
     if ix.get('programId')!=PROGRAM or not ix.get('data'):continue
     b=b58decode(ix['data']);instructions.append(b[:8].hex())
     if not b.startswith(EVENT_CPI_PREFIX):continue
     try:d=decode_event(b[8:-8])
     except ValueError:continue
     if d and d.get('pool')==p['pool'] and d['event'] in ('BuyEvent','SellEvent'):ev.append({**d,'suffix':int.from_bytes(b[-8:],'little')})
    row={'signature':tx['transaction']['signatures'][0],'slot':tx['slot'],'instructions':instructions,'events':len(ev)}
    if ev:
     d=ev[-1];expected=d['pool_quote_token_reserves']+(d['quote_amount_in_with_lp_fee'] if d['event']=='BuyEvent' else -d['quote_amount_out']+d['lp_fee'])
     post=[int(v['uiTokenAmount']['amount']) for v in tx['meta']['postTokenBalances'] if v.get('owner')==p['pool'] and v['mint']=='So11111111111111111111111111111111111111112']
     row.update(kind=d['event'],ix_name=d.get('ix_name'),suffix=d['suffix'],expected=expected,post=post,matches=post==[expected])
    summary.append(row);saved.append(tx)
 (out/'receipts.json').write_text(json.dumps(saved)+'\n');(out/'receipt_audit.json').write_text(json.dumps(summary,indent=2)+'\n')
 print(json.dumps({'transactions':len(saved),'swaps':sum(v['events'] for v in summary),'matches':sum(v.get('matches',False) for v in summary),'mismatches':[v for v in summary if v.get('matches') is False],'no_swap': [v for v in summary if not v['events']]},indent=2))
asyncio.run(main())
