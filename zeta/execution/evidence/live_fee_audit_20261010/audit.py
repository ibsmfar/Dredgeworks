import asyncio,json,sqlite3,ssl,collections,time,statistics,hashlib
from pathlib import Path
import aiohttp,certifi
from zeta.execution.transport import RPC
from zeta.execution.config import api_key
from zeta.execution.pump_events import transaction_events
R=Path('zeta/execution/evidence/live_fee_audit_20261010');R.mkdir(exist_ok=True); C=R/'receipts';C.mkdir(exist_ok=True)
c=sqlite3.connect('file:zeta/execution/runtime/live/ledger.sqlite?mode=ro',uri=True)
events=[(i,at,k,json.loads(d)) for i,at,k,d in c.execute("select id,at,kind,data from events where kind in ('fill','failed','buy_reserved','new_session_requested') order by id")]
bounds=[0,4155,5250,14417,49931,76588,80319,100000000]
records=[(i,at,k,d) for i,at,k,d in events if k in ('fill','failed') and d.get('signature')]
local=Path('zeta/execution/evidence/live_session_5250/receipts')
async def main():
 sem=asyncio.Semaphore(2);done=0;errors={}
 async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where()))) as s:
  rpc=RPC(s,api_key())
  async def fetch(r):
   nonlocal done
   sig=r[3]['signature']; p=C/(sig+'.json'); prior=local/(sig+'.json')
   async with sem:
    if not p.exists():
     try:
      await asyncio.sleep(.25)
      tx=json.loads(prior.read_text()) if prior.exists() else await rpc.transaction(sig)
      if tx is None: errors[sig]='receipt unavailable'
      else:p.write_text(json.dumps(tx))
     except Exception as ex:errors[sig]=str(ex) if isinstance(ex,RuntimeError) else type(ex).__name__
    done+=1
    if done%100==0:print('Receipts checked',done,'/',len(records),'errors',len(errors),flush=True)
  await asyncio.gather(*(fetch(r) for r in records))
 out={'at':time.time(),'scope':'All saved live ledger fill/failed events; no trading or external drive access','receipt_errors':errors,'sessions':[]}
 for lo,hi in zip(bounds,bounds[1:]):
  rs=[r for r in records if lo<=r[0]<hi]; fills=[r for r in rs if r[2]=='fill'];buy={r[3]['position']:r[3] for r in fills if r[3]['side']=='buy'};sell={r[3]['position']:r[3] for r in fills if r[3]['side']=='sell'};closed=set(buy)&set(sell)
  totals=collections.Counter();rates=collections.Counter();sides=collections.defaultdict(collections.Counter);decode_errors=[];receipt_fees=collections.Counter();deposits=0;matched=0;cash_flows=[];fee_by_position=collections.Counter()
  for i,at,k,d in rs:
   p=C/(d['signature']+'.json')
   if not p.exists():continue
   tx=json.loads(p.read_text());meta=tx.get('meta') or {};receipt_fees['failed' if meta.get('err') else 'successful']+=meta.get('fee',0)
   if meta.get('fee',0)!=d.get('fee_lamports',0):receipt_fees['ledger_mismatch_count']+=1
   if k!='fill':continue
   deposits+=d.get('setup_lamports',0)
   try: es=[e for e in transaction_events(tx) if e['event'] in ('BuyEvent','SellEvent') and e.get('pool')]
   except Exception as ex:decode_errors.append({'event':i,'error':str(ex)});continue
   side=d['side']; es=[e for e in es if e['event']==('BuyEvent' if side=='buy' else 'SellEvent')]
   if len(es)!=1:decode_errors.append({'event':i,'swap_count':len(es)});continue
   e=es[0]; matched+=1
   rate=tuple(e.get(k) for k in ['lp_fee_basis_points','protocol_fee_basis_points','coin_creator_fee_basis_points','cashback_fee_basis_points','buyback_fee_basis_points','holder_rewards_bps']);rates[str(rate)]+=1
   for f in ['lp_fee','protocol_fee','coin_creator_fee','cashback','buyback_fee','holder_rewards','pool_creator_fees']:
    v=e.get(f,0);totals[f]+=v;sides[side][f]+=v
   # Authoritative total debit/proceeds difference, avoids treating retained fee buckets as additive charges.
   anchor=e['quote_amount_in'] if side=='buy' else e['quote_amount_out']
   user=e['user_quote_amount_in'] if side=='buy' else e['user_quote_amount_out']
   exact=sum(e.get(f,0) for f in ['lp_fee','protocol_fee','coin_creator_fee','cashback'])
   totals['actual_swap_fee']+=exact;sides[side]['actual_swap_fee']+=exact;fee_by_position[d['position']]+=exact
   if abs((anchor if side=='buy' else user)-d['quote_lamports'])>1: totals['quote_ledger_mismatch_count']+=1
   sides[side]['anchor']+=anchor;sides[side]['user_quote']+=user
  returns=[(sell[p]['quote_lamports']-buy[p]['quote_lamports'])/buy[p]['quote_lamports'] for p in closed]
  gross=sum(sell[p]['quote_lamports']-buy[p]['quote_lamports'] for p in closed)
  acquisition=sum(buy[p]['quote_lamports'] for p in closed)
  netfee=receipt_fees['successful']+receipt_fees['failed']
  w=[v for v in returns if v>0];l=[v for v in returns if v<=0]
  out['sessions'].append(dict(boundary=lo,fill_events=len(fills),decoded_swaps=matched,buys=len(buy),sells=len(sell),closed=len(closed),decode_errors=decode_errors,rates=dict(rates),pool_fee_lamports=dict(totals),side_totals={k:dict(v) for k,v in sides.items()},network_fee_lamports=dict(receipt_fees),deposits_lamports=deposits,acquisition_lamports=acquisition,after_pool_before_network_pnl_lamports=gross,after_network_pnl_lamports=gross-netfee,closed_pool_fees_lamports=sum(fee_by_position[p] for p in closed),mean_return_after_pool_before_network=statistics.mean(returns) if returns else None,win_rate=len(w)/len(returns) if returns else None,mean_winner=statistics.mean(w) if w else None,mean_loser=statistics.mean(l) if l else None,network_drag_on_acquisition=netfee/acquisition if acquisition else None))
 (R/'REPORT.json').write_text(json.dumps(out,indent=2)+'\n')
 for d in out['sessions']:print(json.dumps(d),flush=True)
 print('Saved',R/'REPORT.json','receipt errors',len(errors),flush=True)
asyncio.run(main())
