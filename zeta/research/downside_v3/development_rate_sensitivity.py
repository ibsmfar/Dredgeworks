"""Predeclared 0.5/1/2% development-only rate comparison, unchanged $1/$100 policy."""
import os,time,fcntl,math,json
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from . import policy_overlap_compare as k
from . import liquidity_risk_policy as risk
OUT=k.ROOT/'zeta/generated/genesis_devrate_sensitivity_20261013_v1'
RATES=[.005,.01,.02]

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  k.write(OUT/'process.json',{'pid':os.getpid(),'started':time.time(),'command':'.venv-ml/bin/python -u -m zeta.research.downside_v3.development_rate_sensitivity'})
  k.TICKET=1;k.BANK=100;sim,src=risk.kernel();(OUT/'policy_kernel.py').write_text(src)
  spec=k.read(k.PARENT/'RUN_PROTOCOL.json');models=spec['models'];prev=k.read(k.ROOT/'zeta/generated/genesis_matched_devrate_ticket1_20261012_v1/DEVELOPMENT_CUTOFFS.json');dev=k.ROOT/'zeta/generated/zeta_policy_screen_20261010_v1';cuts={};coin=None
  # Freeze all nine thresholds before loading Genesis tapes or results.
  for m,x in models.items():
   f=dev/(m+'_development_predictions.npz');assert k.sha(f)==prev['models'][m]['development_scores_sha256'];assert k.sha(x['model'])==x['sha256']
   with np.load(f) as z:ps=z['p'];ids=z['coin']
   assert len(ps)==958087 and len(np.unique(ids))==240 and np.isfinite(ps).all()
   if coin is None:coin=ids.copy()
   else:np.testing.assert_array_equal(coin,ids)
   cuts[m]={}
   for rate in RATES:
    n=math.ceil(len(ps)*rate);cut=float(np.partition(ps,len(ps)-n)[len(ps)-n]);called=ps>=cut
    cuts[m][str(rate)]={'cutoff':cut,'requested_rate':rate,'called_rows':int(called.sum()),'actual_rate':float(called.mean()),'scores_at_threshold':int((ps==cut).sum()),'development_scores_sha256':k.sha(f)}
   assert cuts[m]['0.005']['cutoff']==prev['models'][m]['cutoff']
  frozen={'models':cuts,'development_coins':240,'active_rows':958087,'development_day':'2026-08-23','rule':'ceil(N*rate)th largest score; >= cutoff includes ties','genesis_used_to_choose_thresholds':False,'rates_predeclared':RATES}
  if (OUT/'DEVELOPMENT_CUTOFFS.json').exists():assert k.read(OUT/'DEVELOPMENT_CUTOFFS.json')==frozen
  else:k.write(OUT/'DEVELOPMENT_CUTOFFS.json',frozen)
  protocol={'models':models,'development_cutoffs_sha256':k.sha(OUT/'DEVELOPMENT_CUTOFFS.json'),'rate_grid':RATES,'scope':1000,'ticket':1,'bank':100,'position_cap':100,'liquidity_floor':1000,'impact_budget':.01,'policy_kernel_sha256':k.sha(OUT/'policy_kernel.py'),'risk_source_sha256':k.sha(risk.__file__),'shared_pool_source_sha256':k.sha(k.__file__),'runner_sha256':k.sha(__file__),'execution_policy':dict(k.read(risk.OUT/'PROTOCOL.json'),ticket=1,bank=100),'account_scenarios':{'existing':0,'ATA':2039280},'external_access':False,'selection':'No winner rate selected; descriptive predeclared sensitivity, previously exposed Genesis.'}
  if (OUT/'PROTOCOL.json').exists():assert k.read(OUT/'PROTOCOL.json')==protocol
  else:k.write(OUT/'PROTOCOL.json',protocol)
  rows=k.read(k.PARENT/'cohort.json');assert len(rows)==1000;tapes=[];sizes=[];inputs={}
  for row in rows:
   p=k.TAPES/(row['mint']+'.npz');meta=k.read(p.with_suffix('.json'));assert k.sha(p)==meta['sha256'];inputs[str(p)]=meta['sha256']
   with np.load(p) as z:d={a:z[a] for a in z.files}
   d['times']=d['times'].astype(float);d['market_times']=d['times'][d['market']];keep=np.r_[np.where(d['market_times'][:-1]!=d['market_times'][1:])[0],len(d['market_times'])-1];d['mark_times']=d['market_times'][keep];d['mark_prices']=d['prices'][keep];d['fx']=meta['fx'];tapes.append(d)
   cp=k.SOURCE/(row['mint']+'.npz');assert k.sha(cp)==row['sha256'];inputs[str(cp)]=row['sha256']
   with np.load(cp) as z:sizes.append((len(z['k']),np.flatnonzero(z['k']==0)))
   assert len(sizes[-1][1])==len(d['signal_age'])
  k.write(OUT/'INPUTS_VERIFIED.json',{'scope':1000,'hashes':inputs});summary={}
  for m,x in models.items():
   assert k.sha(x['predictions'])==x['prediction_sha256']
   with np.load(x['predictions']) as z:scores=z['p']
   for rate in RATES:
    cut=cuts[m][str(rate)]['cutoff'];signals=[];off=0
    for ci,(n,active) in enumerate(sizes):
     ps=scores[off:off+n][active];off+=n;signals.extend((ci,int(j)) for j in np.flatnonzero(ps>=cut))
    assert off==len(scores)
    for sc,setup in [('existing',0),('ATA',2039280)]:
     name=f'{m}_{sc}_rate{rate}';d=OUT/name;d.mkdir(exist_ok=True);k.write(OUT/'status.json',{'stage':'replay','book':name,'completed':len(summary),'total':18})
     result,records,fills,ar=sim(rows,tapes,signals,'risk',setup);result.update(model=m,scenario=sc,cutoff=cut,development_rate=rate)
     assert result['ticket_usd']==1 and result['initial_cash_usd']==100 and result['max_pending_open_total']<=100
     if rate==.005:
      old=k.read(k.ROOT/'zeta/generated/genesis_matched_devrate_ticket1_20261012_v1'/f'{m}_{sc}'/'RESULTS.json')
      for key,v in old.items():assert result[key]==v,(name,key)
     k.write(d/'RESULTS.json',result);k.write(d/'TRADES.json',records);k.write(d/'FILL_AUDIT.json',fills);np.savez_compressed(d/'TIMELINE.npz',timeline=ar)
     k.write(d/'COMPLETE.json',{'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'hashes':{f:k.sha(d/f) for f in ['RESULTS.json','TRADES.json','FILL_AUDIT.json','TIMELINE.npz']}});summary[name]=result;k.write(OUT/'RESULTS.json',summary)
  charts(summary,cuts)
  k.write(OUT/'COMPLETE.json',{'books':18,'scope':1000,'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'results_sha256':k.sha(OUT/'RESULTS.json'),'six_0_5_books_reproduced':True,'external_access':False,'rate_selected':False});k.write(OUT/'status.json',{'stage':'complete'})

def charts(s,cuts):
 plt.rcParams['text.parse_math']=False;fig,axs=plt.subplots(2,3,figsize=(16,9))
 for col,m in enumerate(['original','equal_coin','unnormalized']):
  for row,sc in enumerate(['existing','ATA']):
   ax=axs[row,col]
   for rate,color in zip(RATES,['#f28ac2','#bd3c96','#673ab7']):
    name=f'{m}_{sc}_rate{rate}';r=s[name]
    with np.load(OUT/name/'TIMELINE.npz') as z:a=z['timeline']
    ax.plot((a[:,0]-a[0,0])/3600,a[:,5]*r['initial_fx']/1e9,color=color,lw=1,label=f"Dev {rate*100:g}%: PnL ${r['realized_net_usd_entry_fx']:+.2f}")
   ax.axhline(100,color='black',ls='--',lw=.7);ax.set(title=f'{m} / {sc}',xlabel='Hours',ylabel='AUM USD',ylim=(0,None));ax.legend(fontsize=8)
 fig.suptitle('Predeclared development signal rates — unchanged $1/$100 execution');fig.tight_layout();fig.savefig(OUT/'comparison.png',dpi=170);plt.close(fig)
 h=['<!doctype html><meta charset="utf-8"><title>Development signal-rate sensitivity</title><style>body{font:16px system-ui;max-width:1450px;margin:30px auto}img{width:100%}td,th{padding:8px;border-bottom:1px solid #ddd}</style><h1>0.5%,1%,2% development signal rates</h1><p>Cutoffs selected before loading replay outcomes, from the same958087 active rows on240 Aug23 development coins. Ties retained. Same1000 Genesis coins, $1 tickets/$100 bankroll, frozen models,1% impact limits, winner-only adds, one pending buy/coin,100-position maximum, $1000 physical quote floor. Fees, delay, snapshot resets and all accounting unchanged. No rate selected based on Genesis PnL, no retraining, no external access.</p><img src="comparison.png"><table><tr><th>Model/scenario/rate</th><th>Cutoff</th><th>Net PnL$</th><th>Signals</th><th>Closed</th><th>Coins</th><th>Win%</th><th>Min AUM$</th><th>Drawdown%</th><th>Peak lots/coin</th></tr>']
 for n,r in s.items():h.append(f"<tr><td>{n}</td><td>{r['cutoff']:.9f}</td><td>{r['realized_net_usd_entry_fx']:+.2f}</td><td>{r['counts']['signals']}</td><td>{r['closed_trades']}</td><td>{r['closed_coins']}</td><td>{r['win_rate']*100:.1f}</td><td>{r['minimum_mtm_aum_usd']:.2f}</td><td>{r['maximum_mtm_drawdown_pct']:.1f}</td><td>{r['max_pending_open_per_coin']}</td></tr>")
 h.append('</table><h2>Development selection audit</h2><table><tr><th>Model</th><th>Target%</th><th>Actual%</th><th>Called rows</th><th>Cutoff</th></tr>')
 for m,v in cuts.items():
  for rate,q in v.items():h.append(f"<tr><td>{m}</td><td>{float(rate)*100:g}</td><td>{q['actual_rate']*100:.6f}</td><td>{q['called_rows']}</td><td>{q['cutoff']:.12f}</td></tr>")
 h.append('</table><p>Prior-exposed cohort, approximate historical reserve resets and whole-second timing; not fresh/live profitability validation. Cash+tokens×latest recorded price for AUM, fixed initial FX; trade PnL entry-day FX. ATA deposits are separately locked, not trading losses. Signal rates on Genesis are not forced to match development rates.</p>');(OUT/'Comparison.html').write_text('\n'.join(h))
if __name__=='__main__':main()
