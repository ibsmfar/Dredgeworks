import asyncio,sqlite3,json,ssl,time,certifi,aiohttp,collections
from pathlib import Path
from zeta.execution.config import api_key
from zeta.execution.transport import RPC
async def main():
 folder=Path('zeta/execution/evidence/live_observation_20261005');p=Path('zeta/execution/runtime/live/ledger.sqlite');c=sqlite3.connect('file:'+str(p.resolve())+'?mode=ro',uri=True)
 s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);events=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events order by id')];c.close()
 fills=[d for _,_,k,d in events if k=='fill'];buy={f['position']:f for f in fills if f['side']=='buy'};fx=fills[0]['usd_per_sol'];net=peak=dd=0;netusd=peakusd=ddusd=0;curves=[];failedfeeusd=0
 for i,t,k,d in events:
  if k=='fill':
   fx=d['usd_per_sol'];net-=d['fee_lamports'];netusd-=d['fee_lamports']/1e9*fx
   if d['side']=='sell':
    b=buy[d['position']];net+=d['quote_lamports']-b['quote_lamports'];netusd+=d['quote_lamports']/1e9*fx-b['quote_lamports']/1e9*b['usd_per_sol']
  elif k=='failed':
   fee=d.get('fee_lamports',0);net-=fee;netusd-=fee/1e9*fx;failedfeeusd+=fee/1e9*fx
  else:continue
  peak=max(peak,net);dd=max(dd,peak-net);peakusd=max(peakusd,netusd);ddusd=max(ddusd,peakusd-netusd);curves.append({'at':t,'realized_after_all_fees_lamports':net,'usd_estimate':netusd})
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=15)) as session:
  rpc=RPC(session,api_key());accounts=await asyncio.gather(*[rpc.call('getTokenAccountsByOwner',[s['wallet'],{'programId':program},{'encoding':'jsonParsed','commitment':'confirmed'}]) for program in ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb')]);balance=(await rpc.call('getBalance',[s['wallet'],{'commitment':'confirmed'}]))['value']
 nonzero=[]
 for group in accounts:
  for a in group['value']:
   info=a['account']['data']['parsed']['info']
   if int(info['tokenAmount']['amount']):nonzero.append({'mint':info['mint'],'amount':info['tokenAmount']['amount']})
 walletdelta=fees=receiptcount=0
 for sig in s['attempts']:
  f=folder/(sig+'.json')
  if not f.exists():continue
  tx=json.loads(f.read_text());meta=tx['meta'];keys=[x['pubkey'] if isinstance(x,dict) else x for x in tx['transaction']['message']['accountKeys']];idx=keys.index(s['wallet']);walletdelta+=meta['postBalances'][idx]-meta['preBalances'][idx];fees+=meta['fee'];receiptcount+=1
 positions=list(s['positions'].values());closed=[x for x in positions if x['state']=='CLOSED'];lat=[f['measurements']['submitted_to_observed_seconds'] for f in fills];slip=[f['measurements']['quote_to_fill_slippage_bps'] for f in fills]
 import numpy as np
 dist=lambda v:{'n':len(v),'median':float(np.median(v)),'p95':float(np.percentile(v,95)),'max':max(v)} if v else None
 perposition=[]
 for p in closed:
  a=[x for x in s['attempts'].values() if x['position']==p['id'] and x['side']=='sell'];perposition.append({'id':p['id'],'mint':p['mint'],'reason':p['exit_reason'],'held_seconds':p['exit_at']-p['entry_at'],'trigger_to_observed_exit_seconds':next(f['measurements']['fill_observed_at'] for f in fills if f['position']==p['id'] and f['side']=='sell')-p['exit_triggered_at'],'gross_pnl_lamports':p['gross_pnl_lamports'],'exit_attempts':len(a)})
 result={'observed_at':time.time(),'entry_window_seconds':s['entry_deadline']-s['created'],'entry_window_closed':s.get('entry_window_closed'),'drain_completed_at':next(t for _,t,k,d in events if k=='drain_complete'),'total_runtime_seconds':next(t for _,t,k,d in events if k=='drain_complete')-s['created'],'closed_positions':len(closed),'wins':sum(p['gross_pnl_lamports']>0 for p in closed),'losses':sum(p['gross_pnl_lamports']<0 for p in closed),'exit_reasons':dict(collections.Counter(p['exit_reason'] for p in closed)),'gross_realized_lamports':s['gross_pnl_lamports'],'network_fees_lamports':s['fees_spent'],'net_realized_lamports':net,'net_realized_usd_estimate':netusd,'usd_note':'Successful cashflows use logged fill FX; failed fees use most recent prior fill FX. Quote marks are sparse, not a full equity curve.','max_realized_drawdown_lamports':dd,'max_realized_drawdown_usd_estimate':ddusd,'setup_locked_lamports':s['setup_locked'],'initial_wallet_lamports':s['initial_balance'],'final_wallet_lamports':balance,'wallet_delta_lamports':balance-s['initial_balance'],'receipts_wallet_delta_lamports':walletdelta,'receipts_fees_lamports':fees,'receipts':receiptcount,'nonzero_token_accounts':nonzero,'ledger_balance_matches_chain':balance==s['protected_lamports']+s['cash']+s['fees_available']+s['fees_reserved'],'cashflow_identity_matches':balance-s['initial_balance']==net-s['setup_locked'],'attempts':len(s['attempts']),'successful_fills':len(fills),'failed_onchain':sum(k=='failed' and d.get('fee_lamports',0)>0 for _,_,k,d in events),'expired_attempts':sum(k=='failed' and d.get('fee_lamports',0)==0 for _,_,k,d in events),'unsent_cancellations':sum(k=='unsent_cancelled' for _,_,k,d in events),'max_submission_to_observed_fill_seconds':dist(lat),'quote_to_fill_slippage_bps':dist(slip),'skips':s['skips'],'alerts':dict(collections.Counter(x['reason'] for x in s['alerts'])),'positions':perposition,'realized_curve':curves}
 (folder/'final_audit.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({k:v for k,v in result.items() if k not in ('positions','realized_curve')},indent=2))
asyncio.run(main())
