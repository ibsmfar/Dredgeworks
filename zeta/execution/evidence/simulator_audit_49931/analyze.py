import sqlite3,json,statistics,collections
from pathlib import Path
root=Path(__file__).resolve().parents[4];out=Path(__file__).parent;paper=root/'zeta/execution/runtime/paper_comparison/1791248261761'
def stats(v):
 v=sorted(v)
 return {'n':len(v),'mean':statistics.mean(v),'p50':statistics.median(v),'p95':v[min(len(v)-1,int(.95*(len(v)-1)))],'max':max(v)} if v else None
c=sqlite3.connect('file:'+str(root/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True);c.execute('begin');state=json.loads(c.execute('select data from snapshot').fetchone()[0]);rows=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events where id>=49931 and id<=76586')];c.close()
liveclosed={state['positions'][d['position']]['signal']:state['positions'][d['position']] for i,t,k,d in rows if k=='fill' and d['side']=='sell'}
workers={};fills=[]
for i,t,k,d in rows:
 if k=='worker_started':workers[(d['position'],d['side'])]=(t,d)
 if k=='fill':fills.append((t,d,workers.get((d['position'],d['side']))))
live={}
for side in ('buy','sell'):
 fs=[x for x in fills if x[1]['side']==side];live[side]={'trigger_to_observed':stats([x[1]['measurements']['trigger_to_observed_seconds'] for x in fs]),'queue':stats([x[2][1]['queue_seconds'] for x in fs if x[2]]),'submitted_to_observed':stats([x[1]['measurements']['submitted_to_observed_seconds'] for x in fs if x[1]['measurements']['submitted_to_observed_seconds'] is not None])}
results=[]
for cap in (5,10,20,30,50,80,100):
 s=json.loads((paper/f'cap_{cap}.json').read_text());closed=[p for p in s['lots'].values() if p['state']=='closed'];wins=[p for p in closed if p['pnl']>0];loss=[p for p in closed if p['pnl']<=0];common=[p for p in closed if p['signal'] in liveclosed]
 buckets=[]
 for name,lo,hi in [('under2',0,2),('2to5',2,5),('5to10',5,10),('10plus',10,float('inf'))]:
  ps=[p for p in closed if lo<=p['exit_at']-p['trigger_at']<hi];buckets.append({'delay':name,'n':len(ps),'mean_return_pct':statistics.mean(p['pnl']/p['cost']*100 for p in ps) if ps else None,'pnl_sol':sum(p['pnl'] for p in ps)/1e9})
 r={'cap':cap,'n':len(closed),'wins':len(wins),'losses':len(loss),'gross_sol':s['gross']/1e9,'gross_cashflow_usd':s['cashflow_usd'],'network_fees_sol':s['fees']/1e9,'network_fees_usd':s['fee_usd'],'successful_leg_fees_sol':len(closed)*2*10000/1e9,'failed_leg_fees_sol':(s['fees']-len(closed)*2*10000)/1e9,'net_sol':(s['gross']-s['fees'])/1e9,'net_usd':s['cashflow_usd']-s['fee_usd'],'mean_winner_pct':statistics.mean(p['pnl']/p['cost']*100 for p in wins),'mean_loser_pct':statistics.mean(p['pnl']/p['cost']*100 for p in loss),'constant_50cent_gross_usd':sum(.5*p['pnl']/p['cost'] for p in closed),'exit_delay':stats([p['exit_at']-p['trigger_at'] for p in closed]),'pre_submit_exit_delay':stats([p['submitted_at']-p['trigger_at'] for p in closed]),'post_submit_exit_delay':stats([p['exit_at']-p['submitted_at'] for p in closed]),'loss_exit_delay':stats([p['exit_at']-p['trigger_at'] for p in loss]),'delay_buckets':buckets,'same_signal_comparison':{'n':len(common),'live_gross_sol':sum(liveclosed[p['signal']]['gross_pnl_lamports'] for p in common)/1e9,'paper_gross_sol':sum(p['pnl'] for p in common)/1e9},'flat_impact_base_total':sum(v[0] for v in s['impact'].values()),'flat_impact_quote_total':sum(v[1] for v in s['impact'].values())}
 results.append(r)
result={'live':live,'paper':results,'limitations':['No historical pool snapshots or transaction marks saved by paper worker; no exact zero-delay/no-impact replay possible','Matched filled signals are a selected subset, not all model opportunities','Delay/PnL association is not a causal estimate','Paper quote reserve shifts survive round trips; sum quote shifts equals negative gross PnL; triggers use unshifted observed marks']}
(out/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps({'live':live,'paper':[r for r in results if r['cap'] in (5,30)]},indent=2))
