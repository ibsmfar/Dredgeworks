import sqlite3,json,time,subprocess,collections
from pathlib import Path
folder=Path('zeta/execution/evidence/live_observation_20261005');p=Path('zeta/execution/runtime/live/ledger.sqlite')
c=sqlite3.connect('file:'+str(p.resolve())+'?mode=ro',uri=True,timeout=3);c.execute('begin')
s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);events=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute("select id,at,kind,data from events where kind in ('fill','failed','entry_window_closed','drain_complete','alert','unsent_cancelled') order by id")];c.close()
states=collections.Counter(p['state'] for p in s['positions'].values());fills=[d for _,_,k,d in events if k=='fill'];buys={f['position']:f for f in fills if f['side']=='buy'};gross=0;fees=0;net=0;peak=0;dd=0;latencies=[];slips=[]
for f in fills:
 fee=f['fee_lamports']/1e9*f['usd_per_sol'];fees+=fee;net-=fee
 if f['side']=='sell':
  b=buys[f['position']];g=f['quote_lamports']/1e9*f['usd_per_sol']-b['quote_lamports']/1e9*b['usd_per_sol'];gross+=g;net+=g
 peak=max(peak,net);dd=max(dd,peak-net)
 m=f.get('measurements',{})
 if m.get('submitted_to_observed_seconds') is not None:latencies.append(m['submitted_to_observed_seconds'])
 if m.get('quote_to_fill_slippage_bps') is not None:slips.append(m['quote_to_fill_slippage_bps'])
proc=subprocess.run(['ps','-p','69128','-o','pid=,etime=,stat='],text=True,capture_output=True).stdout.strip()
failed_fee_lamports=sum(d.get('fee_lamports',0) for _,_,k,d in events if k=='failed')
last_fx=fills[-1]['usd_per_sol'] if fills else 0
record={'at':time.time(),'process':proc or None,'entry_seconds_remaining':max(0,s.get('entry_deadline',0)-time.time()),'entry_window_closed':s.get('entry_window_closed',False),'states':dict(states),'attempts':len(s['attempts']),'unresolved':[{k:a.get(k) for k in ('signature','side','submitted_at')} for a in s['attempts'].values() if not a['resolved']],'fills':len(fills),'gross_realized_usd':gross,'successful_order_fees_usd':fees,'realized_less_successful_fees_usd':net,'realized_curve_drawdown_usd':dd,'failed_fee_lamports':failed_fee_lamports,'realized_less_all_fees_usd_estimate':net-failed_fee_lamports/1e9*last_fx,'fees_spent_lamports':s['fees_spent'],'setup_locked_lamports':s['setup_locked'],'skips':s['skips'],'alert_counts':dict(collections.Counter(a['reason'] for a in s['alerts'])),'recent_alerts':s['alerts'][-3:],'latest_fills':fills[-3:],'open':[{k:p.get(k) for k in ('id','mint','state','entry_at','exit_reason','cost_lamports','tokens')} for p in s['positions'].values() if p['state'] not in ('CLOSED','BUY_FAILED')],'submission_to_observation_seconds':latencies,'quote_to_fill_slippage_bps':slips,'drain_complete':any(k=='drain_complete' for _,_,k,d in events)}
with (folder/'observations.jsonl').open('a') as f:f.write(json.dumps(record)+'\n')
(folder/'latest.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps({k:v for k,v in record.items() if k not in ('latest_fills','open','submission_to_observation_seconds','quote_to_fill_slippage_bps','recent_alerts')},indent=2))
