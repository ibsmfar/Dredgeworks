import sqlite3,json,statistics,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4]
c=sqlite3.connect('file:'+str(ROOT/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True)
events=[(i,t,k,json.loads(d)) for i,t,k,d in c.execute('select id,at,kind,data from events order by id')];c.close()
bounds=[1]+[i for i,t,k,d in events if k=='new_session_requested']
buys={};trades=[];failfees={}
for i,t,k,d in events:
 if k=='failed' and d.get('position'):failfees[d['position']]=failfees.get(d['position'],0)+d.get('fee_lamports',0)
for i,t,k,d in events:
 if k!='fill':continue
 if d['side']=='buy':buys[d['position']]=(i,d);continue
 if d['position'] not in buys:continue
 bi,b=buys[d['position']];cost=b['quote_lamports'];proceeds=d['quote_lamports'];fees=b['fee_lamports']+d['fee_lamports']+failfees.get(d['position'],0)
 trades.append(dict(position=d['position'],mint=b.get('mint'),session=max(x for x in bounds if x<=bi),buy_event=bi,sell_event=i,cost_lamports=cost,proceeds_lamports=proceeds,fees_lamports=fees,gross_return_pct=100*(proceeds-cost)/cost,net_return_pct=100*(proceeds-cost-fees)/cost))
# Mint is in reservation events rather than fill events.
mints={d['id']:d.get('mint') for i,t,k,d in events if k=='buy_reserved' and 'id' in d}
for t in trades:t['mint']=mints.get(t['position'],t['mint'])
def quantile(v,q):
 v=sorted(v);p=(len(v)-1)*q;a=int(p);b=min(a+1,len(v)-1);return v[a]+(v[b]-v[a])*(p-a)
def describe(ts):
 losing=[t for t in ts if t['net_return_pct']<0];v=[-t['net_return_pct'] for t in losing]
 if not v:return dict(completed=len(ts),losers=0)
 buckets=[sum(lo<=x<hi for x in v) for lo,hi in [(0,10),(10,15),(15,20),(20,30),(30,50),(50,float('inf'))]]
 return dict(completed=len(ts),losers=len(v),losing_coins=len(set(t['mint'] for t in losing)),mean_loss_pct=statistics.mean(v),median_loss_pct=statistics.median(v),p75_loss_pct=quantile(v,.75),p90_loss_pct=quantile(v,.9),p95_loss_pct=quantile(v,.95),worst_loss_pct=max(v),loss_buckets_0_10_15_20_30_50_inf=buckets,loser_net_sol=sum(t['proceeds_lamports']-t['cost_lamports']-t['fees_lamports'] for t in losing)/1e9)
result=dict(at=time.time(),method='Actual paired automated buy/sell SOL proceeds relative to actual SOL acquisition cost, minus successful buy/sell and position-associated failed-attempt network fees. AMM costs embedded. Deposits excluded. Failed buys without holdings excluded. Interrupted session4155 and manual liquidations excluded from pooled result. Trade-weighted, correlated lots.',sessions={str(b):describe([t for t in trades if t['session']==b]) for b in bounds},pooled=describe([t for t in trades if t['session']!=4155]),trades=trades)
out=Path(__file__).parent/'results.json';out.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({k:v for k,v in result.items() if k!='trades'},indent=2))
