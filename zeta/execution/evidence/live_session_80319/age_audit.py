import asyncio,json,sqlite3,time,ssl
from pathlib import Path
import aiohttp,certifi
from zeta.execution.transport import RPC
from zeta.execution.config import api_key
from zeta.execution.market import MIGRATION,migrations
F=Path(__file__).parent
async def main():
 trades=json.load(open(F/'trade_analysis.json'))['trades'];wanted={t['mint'] for t in trades};found={};count=0
 async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where()))) as session:
  rpc=RPC(session,api_key());sigs=await rpc.call('getSignaturesForAddress',[MIGRATION,{'limit':1000,'commitment':'confirmed'}])
  for s in sigs:
   if s.get('blockTime',0)<1791295945:break
   if s.get('err') is not None:continue
   await asyncio.sleep(.12)
   tx=await rpc.transaction(s['signature']);count+=1
   if tx:
    for m in migrations(tx):
     if m['mint'] in wanted:found[m['mint']]={**m,'signature':s['signature']}
   if len(found)==len(wanted):break
 c=sqlite3.connect('file:zeta/execution/runtime/live/ledger.sqlite?mode=ro',uri=True)
 events=[(k,json.loads(d)) for k,d in c.execute('select kind,data from events where id>=80319')]
 buys={d['position']:d for k,d in events if k=='fill' and d['side']=='buy'};obs={d['position']:d for k,d in events if k=='exit_observation'}
 for t in trades:
  m=found.get(t['mint']);t['coin_age_at_entry_seconds']=buys[t['position']]['at']-m['start'] if m else None
  o=obs.get(t['position'],{});trigger=o.get('current_return');t['trigger_return_pct']=trigger*100 if trigger is not None else None
  t['trigger_to_fill_change_pp']=t['return_pct']-trigger*100 if trigger is not None else None
 edges=[0,10,30,60,120,300,600,1200,1800,3600,7200,14400,21600,43201];labels=['0–9s','10–29s','30–59s','1–2m','2–5m','5–10m','10–20m','20–30m','30–60m','1–2h','2–4h','4–6h','6–12h'];bins=[]
 import statistics
 for lo,hi,label in zip(edges,edges[1:],labels):
  ts=[t for t in trades if t['coin_age_at_entry_seconds'] is not None and lo<=t['coin_age_at_entry_seconds']<hi]
  if not ts:continue
  sl=[t for t in ts if t['exit_reason']=='stop_loss'];tp=[t for t in ts if t['exit_reason']=='take_profit']
  avg=lambda a,k:statistics.mean(t[k] for t in a if t.get(k) is not None) if any(t.get(k) is not None for t in a) else None
  bins.append(dict(bin=label,trades=len(ts),coins=len({t['mint'] for t in ts}),win_pct=100*sum(t['return_pct']>0 for t in ts)/len(ts),avg_return_pct=avg(ts,'return_pct'),stop_exits=len(sl),avg_stop_fill_pct=avg(sl,'return_pct'),avg_stop_trigger_pct=avg(sl,'trigger_return_pct'),avg_stop_trigger_to_fill_change_pp=avg(sl,'trigger_to_fill_change_pp'),take_profit_exits=len(tp),avg_tp_fill_pct=avg(tp,'return_pct'),avg_tp_trigger_pct=avg(tp,'trigger_return_pct')))
 out=dict(at=time.time(),scope='Read-only migration timestamps and session 80319 actual fill/trigger comparison; trigger-to-fill changes include AMM pricing, fees and market changes, not pure delay attribution',matched_coins=len(found),total_coins=len(wanted),transaction_reads=count,graduations=found,age_bins=bins,trades=trades)
 (F/'age_audit.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps({k:v for k,v in out.items() if k not in ('trades','graduations')},indent=2))
asyncio.run(main())
