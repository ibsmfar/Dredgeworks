import asyncio,collections,json,sqlite3,statistics,time
from pathlib import Path
import aiohttp
from zeta.execution.ledger import load_state
from zeta.execution.transport import RPC
from zeta.execution.config import api_key
F=Path(__file__).parent;FX=120.625
c=sqlite3.connect('file:zeta/execution/runtime/live/ledger.sqlite?mode=ro',uri=True);c.execute('begin');s=load_state(c)
rows=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events where id>=80319')];c.close()
b={d['position']:d for _,_,k,d in rows if k=='fill' and d['side']=='buy'}
trades=[]
for _,_,k,d in rows:
 if k!='fill' or d['side']!='sell':continue
 a=b[d['position']];p=s['positions'][d['position']];gross=d['quote_lamports']-a['quote_lamports'];fees=a['fee_lamports']+d['fee_lamports']
 trades.append(dict(position=d['position'],mint=p['mint'],exit_reason=p.get('exit_reason'),holding_seconds=d['at']-a['at'],gross_sol=gross/1e9,net_usd=(gross-fees)/1e9*FX,return_pct=gross/a['quote_lamports']*100,buy_latency=a.get('measurements',{}).get('trigger_to_observed_seconds'),sell_latency=d.get('measurements',{}).get('trigger_to_observed_seconds')))
def agg(ts):
 wins=[x for x in ts if x['return_pct']>0];loss=[x for x in ts if x['return_pct']<=0]
 return dict(trades=len(ts),wins=len(wins),win_pct=100*len(wins)/len(ts),avg_winner_pct=statistics.mean(x['return_pct'] for x in wins) if wins else None,avg_loser_pct=statistics.mean(x['return_pct'] for x in loss) if loss else None,net_usd=sum(x['net_usd'] for x in ts),gross_usd=sum(x['gross_sol'] for x in ts)*FX,avg_hold_seconds=statistics.mean(x['holding_seconds'] for x in ts),worst_pct=min(x['return_pct'] for x in ts),best_pct=max(x['return_pct'] for x in ts))
async def main():
 failures=[];sem=asyncio.Semaphore(1)
 async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),connector=aiohttp.TCPConnector(ssl=__import__("ssl").create_default_context(cafile=__import__("certifi").where()))) as session:
  rpc=RPC(session,api_key())
  async def get(d):
   sig=d['signature'];a=s['attempts'][sig];p=s['positions'][a['position']]
   async with sem:
    try:
     await asyncio.sleep(.12)
     tx=await rpc.transaction(sig)
    except Exception as e:return dict(signature=sig,side=a['side'],mint=p['mint'],fetch_error=str(e),error_names=['fetch_unavailable'])
   meta=(tx or {}).get('meta',{});logs=meta.get('logMessages') or []
   import re
   names=[m.group(1) for line in logs if (m:=re.search(r'Error Code: ([A-Za-z0-9_]+)',line))]
   return dict(signature=sig,side=a['side'],mint=p['mint'],fee_lamports=d.get('fee_lamports',0),chain_error=meta.get('err'),error_names=names,units=meta.get('computeUnitsConsumed'))
  failures=await asyncio.gather(*(get(d) for _,_,k,d in rows if k=='failed'))
 fees=sum(d.get('fee_lamports',0) for _,_,k,d in rows if k in ('fill','failed'))
 report=dict(at=time.time(),scope='Session 80319 read-only ledger and failed transaction RPC audit; USD fixed at 120.625; returns before network fees; net excludes refundable deposits',overall=agg(trades),network_fees_usd=fees/1e9*FX,failed_fee_usd=sum(x.get('fee_lamports',0) for x in failures)/1e9*FX,net_all_fees_usd=sum(x['gross_sol'] for x in trades)*FX-fees/1e9*FX,by_coin={m:agg([x for x in trades if x['mint']==m]) for m in sorted({x['mint'] for x in trades})},by_exit={m:agg([x for x in trades if x['exit_reason']==m]) for m in sorted({x['exit_reason'] for x in trades})},failure_groups=dict(collections.Counter(x['side']+':'+','.join(x['error_names'])+':'+json.dumps(x.get('chain_error')) for x in failures)),cancellations=dict(collections.Counter(d.get('reason') for _,_,k,d in rows if k=='unsent_cancelled')),build_errors=dict(collections.Counter(d.get('reason') for _,_,k,d in rows if k=='order_error')),trades=trades,failures=failures)
 (F/'trade_analysis.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps({k:v for k,v in report.items() if k not in ('trades','failures')},indent=2))
asyncio.run(main())
