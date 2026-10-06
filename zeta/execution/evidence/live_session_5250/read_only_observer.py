import sqlite3,json,time,collections,statistics
from pathlib import Path
c=sqlite3.connect('file:zeta/execution/runtime/live/ledger.sqlite?mode=ro',uri=True);c.execute('begin')
s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);start=c.execute("select max(id) from events where kind='new_session_requested'").fetchone()[0]
if start is None:raise RuntimeError('No new session boundary')
e=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events where id>=? order by id',(start,))];c.close()
fills=[d for i,t,k,d in e if k=='fill'];buy={d['position']:d for d in fills if d['side']=='buy'};ids={d['position'] for i,t,k,d in e if k=='prediction'};ps=[p for p in s['positions'].values() if p['id'] in ids]
fees=0;gross=0;usd=0;fx=120.3;peak=dd=0
for i,t,k,d in e:
 if k=='fill':
  fx=d['usd_per_sol'];fees+=d['fee_lamports'];usd-=d['fee_lamports']/1e9*fx
  if d['side']=='sell':
   b=buy[d['position']];gross+=d['quote_lamports']-b['quote_lamports'];usd+=d['quote_lamports']/1e9*fx-b['quote_lamports']/1e9*b['usd_per_sol']
 elif k=='failed':fees+=d.get('fee_lamports',0);usd-=d.get('fee_lamports',0)/1e9*fx
 peak=max(peak,usd);dd=max(dd,peak-usd)
def dist(v):return {'n':len(v),'median':statistics.median(v),'max':max(v)} if v else None
r={'at':time.time(),'boundary':start,'elapsed':time.time()-e[0][1],'remaining':max(0,s.get('entry_deadline',0)-time.time()),'closed_window':s.get('entry_window_closed'),'drained':any(k=='drain_complete' for i,t,k,d in e),'states':dict(collections.Counter(p['state'] for p in ps)),'buy_fills':len(buy),'sell_fills':sum(d['side']=='sell' for d in fills),'gross_sol':gross/1e9,'fees_sol':fees/1e9,'net_realized_less_all_fees_usd':usd,'realized_drawdown_usd':dd,'skips':dict(collections.Counter(d['reason'] for i,t,k,d in e if k=='skipped')),'cancellations':dict(collections.Counter(d.get('reason','unknown') for i,t,k,d in e if k=='unsent_cancelled')),'errors':[d for i,t,k,d in e if k=='order_error'],'alerts':[d for i,t,k,d in e if k=='alert'],'rebroadcasts':dict(collections.Counter(d['outcome'] for i,t,k,d in e if k=='rebroadcast_result')),'failed':sum(k=='failed' for i,t,k,d in e),'unresolved':sum(not a['resolved'] for a in s['attempts'].values()),'latency':{side:dist([d['measurements']['trigger_to_observed_seconds'] for d in fills if d['side']==side and 'trigger_to_observed_seconds' in d['measurements']]) for side in ('buy','sell')}}
folder=Path('zeta/execution/evidence/live_session_'+str(start));folder.mkdir(exist_ok=True)
(folder/'latest.json').write_text(json.dumps(r,indent=2)+'\n')
with (folder/'observations.jsonl').open('a') as f:f.write(json.dumps(r)+'\n')
out={k:v for k,v in r.items() if k!='errors'};out['error_counts']=dict(collections.Counter(str((d.get('side'),d.get('stage'),d.get('http_status'),d.get('instruction_error'))) for d in r['errors']));print(json.dumps(out))
