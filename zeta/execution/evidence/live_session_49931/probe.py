"""Bounded read-only five-second observations. No wallet signing or runtime control."""
import sqlite3,json,time,statistics,collections,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[4];folder=Path(__file__).parent/('probe_'+str(int(time.time())));folder.mkdir()
start=time.monotonic();baseline=None
for index in range(37):
 if index:time.sleep(max(0,start+index*5-time.monotonic()))
 c=sqlite3.connect('file:'+str(root/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True);c.execute('begin')
 s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);rows=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events where id>=49931 order by id')];c.close()
 if sum(k=='new_session_requested' for i,t,k,d in rows)!=1:raise RuntimeError('Session changed')
 paper=Path(s['paper_comparison_path']);comparison=json.loads((paper/'comparison.json').read_text());base=json.loads((paper/'live_baseline.json').read_text())['account']
 if baseline is None:baseline=base
 fills=[d for i,t,k,d in rows if k=='fill'];buys={d['position']:d for d in fills if d['side']=='buy'};sells=[d for d in fills if d['side']=='sell']
 def dist(v):return {'n':len(v),'mean':statistics.mean(v),'median':statistics.median(v),'max':max(v)} if v else None
 def count(kind,key):return dict(collections.Counter(d.get(key,'unknown') for i,t,k,d in rows if k==kind))
 active=[p for p in s['positions'].values() if p['state'] not in ('CLOSED','BUY_FAILED')]
 metrics={'buy_fills':len(buys),'sell_fills':len(sells),'states':dict(collections.Counter(p['state'] for p in active)),
 'net_sol':(s['gross_pnl_lamports']-base['gross_pnl_lamports']-s['fees_spent']+base['fees_spent_lamports'])/1e9,
 'fees_sol':(s['fees_spent']-base['fees_spent_lamports'])/1e9,'new_deposits_sol':(s['setup_locked']-base['setup_locked_lamports'])/1e9,
 'fee_available_net_sol':max(0,s['fees_available']-s.get('fee_deficit_lamports',0))/1e9,'fee_deficit_lamports':s.get('fee_deficit_lamports',0),
 'unresolved':sum(not a['resolved'] for a in s['attempts'].values()),'failed_attempts':sum(k=='failed' for i,t,k,d in rows),
 'skips':count('skipped','reason'),'cancellations':count('unsent_cancelled','reason'),
 'errors':[{'id':i,'at':t,'kind':k,**d} for i,t,k,d in rows if k in ('order_error','worker_error','feed_error','alert')],
 'latency':{side:dist([d['measurements']['trigger_to_observed_seconds'] for d in fills if d['side']==side and d.get('measurements',{}).get('trigger_to_observed_seconds') is not None]) for side in ('buy','sell')},
 'holding_seconds':dist([d['at']-buys[d['position']]['at'] for d in sells if d['position'] in buys]),
 'entry_window_closed':s.get('entry_window_closed'),'entry_seconds_remaining':max(0,s['entry_deadline']-time.time())}
 sample={'at':time.time(),'probe_seconds':time.monotonic()-start,'last_event_id':rows[-1][0],'last_event_age':time.time()-rows[-1][1],'live':metrics,'paper_age':time.time()-comparison['at'],'paper':comparison}
 with (folder/'observations.jsonl').open('a') as f:f.write(json.dumps(sample)+'\n')
 (folder/'latest.json').write_text(json.dumps(sample,indent=2))
 # Retain full state privately in evidence for exact lot-level follow-up (no signed wires).
 safe={k:v for k,v in s.items() if k!='attempts'}
 (folder/'live_state_latest.json').write_text(json.dumps(safe))
 if index%6==0:print(json.dumps({'elapsed':round(sample['probe_seconds']),'live_buys':metrics['buy_fills'],'live_sells':metrics['sell_fills'],'net_sol':metrics['net_sol'],'failed':metrics['failed_attempts'],'errors':len(metrics['errors']),'paper_age':round(sample['paper_age'],2),'paper':[{k:r.get(k) for k in ('cap','open','closed','valid','coverage_gaps')} for r in comparison['caps']]}),flush=True)
(folder/'COMPLETE.json').write_text(json.dumps({'duration':time.monotonic()-start,'samples':37}));print('SAVED '+str(folder),flush=True)
