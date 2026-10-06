"""Read-only session monitor. No signer or trading-runtime imports."""
import json,sqlite3,time,collections,statistics,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[5];folder=Path(__file__).parent
previous=json.loads((folder/'latest.json').read_text()) if (folder/'latest.json').exists() else None
c=sqlite3.connect('file:'+str(root/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True);c.execute('begin');s=json.loads(c.execute('select data from snapshot').fetchone()[0]);rows=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events where id>=76588 order by id')];c.close()
if sum(k=='new_session_requested' for i,t,k,d in rows)!=1:raise RuntimeError('Session changed')
p=root/'zeta/execution/runtime/paper_comparison/1791257650982';paper=json.loads((p/'comparison.json').read_text());base=json.loads((p/'live_baseline.json').read_text())['account'];fills=[d for i,t,k,d in rows if k=='fill'];buys={d['position']:d for d in fills if d['side']=='buy'};sells=[d for d in fills if d['side']=='sell'];usd=0;fx=paper['fx']
for i,t,k,d in rows:
 if k=='fill':
  usd-=d['fee_lamports']/1e9*d['usd_per_sol']
  if d['side']=='sell':
   b=buys[d['position']];usd+=(d['quote_lamports']*d['usd_per_sol']-b['quote_lamports']*b['usd_per_sol'])/1e9
 elif k=='failed':usd-=d.get('fee_lamports',0)/1e9*fx
active=[x for x in s['positions'].values() if x['state'] not in ('CLOSED','BUY_FAILED')]
def dist(v):return {'n':len(v),'mean':statistics.mean(v),'median':statistics.median(v),'max':max(v)} if v else None
processes=[]
for r in subprocess.check_output(['ps','-axo','pid=,etime=,command='],text=True).splitlines():
 a=r.strip().split(None,2)
 if len(a)==3 and a[2].startswith(('/','zeta/')) and '-m zeta.execution run' in a[2]:processes.append(a[:2])
result={'at':time.time(),'session':76588,'processes':processes,'last_event_id':rows[-1][0],'last_event_age':time.time()-rows[-1][1],'entry_minutes_remaining':(s['entry_deadline']-time.time())/60,'closed_window':s.get('entry_window_closed'),'buys':len(buys),'sells':len(sells),'active':[{'id':x['id'],'state':x['state'],'entry_at':x.get('entry_at'),'exit_triggered_at':x.get('exit_triggered_at')} for x in active],'unresolved':sum(not a['resolved'] for a in s['attempts'].values()),'net_sol':(s['gross_pnl_lamports']-base['gross_pnl_lamports']-s['fees_spent']+base['fees_spent_lamports'])/1e9,'realized_usd':usd,'usd_method':'fill-time FX for fills; current FX for failed fees; open inventory excluded','fees_sol':(s['fees_spent']-base['fees_spent_lamports'])/1e9,'deposits_sol':(s['setup_locked']-base['setup_locked_lamports'])/1e9,'fees_available_sol':max(0,s['fees_available']-s.get('fee_deficit_lamports',0))/1e9,'deficit':s.get('fee_deficit_lamports',0),'latency':{side:dist([d['measurements']['trigger_to_observed_seconds'] for d in fills if d['side']==side and d.get('measurements',{}).get('trigger_to_observed_seconds') is not None]) for side in ('buy','sell')},'queue_seconds':dist([d['queue_seconds'] for i,t,k,d in rows if k=='worker_started' and 'queue_seconds' in d]),'skips':dict(collections.Counter(d['reason'] for i,t,k,d in rows if k=='skipped')),'errors':[{'id':i,'at':t,'kind':k,**d} for i,t,k,d in rows if k in ('alert','order_error','worker_error','feed_error')],'paper_age':time.time()-paper['at'],'paper':paper}
(folder/(str(int(result['at']))+'.json')).write_text(json.dumps(result,indent=2));(folder/'latest.json').write_text(json.dumps(result,indent=2))
print(json.dumps({k:v for k,v in result.items() if k not in ('paper','errors','active')}));print('active',result['active']);print('new_errors',[e for e in result['errors'] if not previous or e['id']>previous['last_event_id']]);print('paper',[(x['cap'],x['closed'],x['open'],x['valid'],x.get('coverage_gaps'),x.get('entries_paused'),x.get('halted'),x['net_realized_sol']) for x in paper['caps']]);print('previous',None if previous is None else {k:previous.get(k) for k in ('at','buys','sells','net_sol','last_event_id')})
