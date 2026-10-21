"""Matched local Genesis portfolio comparison at development-derived top-2% cutoffs."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import sys,time,fcntl,traceback,shutil
from pathlib import Path
from collections import Counter
import numpy as np
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pool import Pool,SharedPool,fee
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha
OUT=ROOT/'zeta/generated/genesis_top2_20261010_v1'
SCREEN=ROOT/'zeta/generated/zeta_policy_screen_20261010_v1'
BASE=ROOT/'zeta/generated/genesis_zeta_1_baseline_audit_20261010_v1'

def pulse(stage,**kw):
 d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw);write(OUT/'status.json',d);print(d,flush=True)

def initialize(rows):
 reference=read(g.OUT/'RUN_PROTOCOL.json');d=read(SCREEN/'DEVELOPMENT_DIAGNOSTIC.json');frozen=read(ROOT/'zeta/research/FROZEN_CURRENT.json')
 models={}
 for v in ['original','equal_coin','unnormalized']:
  source=BASE if v=='original' else g.OUT
  m=g.local(ROOT/'zeta/generated/zeta_tune_20261004_v1/model.txt' if v=='original' else g.MODELS/v/'model.txt')
  h=frozen['model_sha256'] if v=='original' else reference['models'][v]['sha256']
  cut=next(r['cutoff'] for r in d['policies'] if r['model']==v and r['top_fraction']==.02)
  if sha(m)!=h or d['models_sha256'][v]!=h:raise ValueError('Model identity mismatch')
  predictions=g.local(source/f'{v}_predictions.npz');s=read(source/'SCORED.json');expected=s['sha256'] if v=='original' else s['prediction_sha256'][v]
  if sha(predictions)!=expected:raise ValueError('Prediction digest mismatch')
  if v=='original':
   if read(source/'RUN_PROTOCOL.json')['models']['original']['sha256']!=h:raise ValueError('Prediction model mismatch')
  models[v]=dict(model=str(m),sha256=h,cutoff=cut,predictions=str(predictions),prediction_sha256=expected)
 spec={k:v for k,v in reference.items() if k not in ('models','code_sha256','cutoff_changes')}
 spec.update(models=models,cutoff_changes=True,cutoff_source='Top 2% of all active signals across the 240 retained Aug23 development coins; fixed score thresholds applied to Genesis, not Genesis percentile selection.',development_report_sha256=sha(SCREEN/'DEVELOPMENT_DIAGNOSTIC.json'),reference_replay_protocol_sha256=sha(g.OUT/'RUN_PROTOCOL.json'),cashback_policy='Accrual separately reported; no fabricated claim or reinvestment; cash-only bankroll admission.',comparison='Three frozen classifiers, six independent identically funded books',code_sha256={str(Path(__file__).relative_to(ROOT)):sha(__file__),str(Path(g.replay.__file__).relative_to(ROOT)):sha(g.replay.__file__),str(Path(g.replay.__file__).with_name('pool.py').relative_to(ROOT)):sha(Path(g.replay.__file__).with_name('pool.py')),str(Path(g.replay.__file__).with_name('cash.py').relative_to(ROOT)):sha(Path(g.replay.__file__).with_name('cash.py'))})
 if (OUT/'RUN_PROTOCOL.json').exists() and read(OUT/'RUN_PROTOCOL.json')!=spec:raise ValueError('Protocol changed')
 write(OUT/'RUN_PROTOCOL.json',spec);write(OUT/'cohort.json',rows)
 link=OUT/'tapes'
 if not link.exists():link.symlink_to(g.local(g.TAPES/'tapes'),target_is_directory=True)
 if g.local(link)!=g.local(g.TAPES/'tapes'):raise ValueError('Unexpected tapes link')
 return spec

def run_books(rows,spec,limit=None):
 folder=OUT/(f'smoke_{limit}' if limit else 'replay');folder.mkdir(exist_ok=True);use=rows[:limit] if limit else rows;n=sum(r['rows'] for r in use);results={};g.replay.OUT=OUT
 for v,m in spec['models'].items():
  with np.load(m['predictions']) as z:p=z['p'][:n]
  if len(p)!=n or not np.isfinite(p).all():raise ValueError('Prediction row count/value mismatch')
  for setup in spec['setup_scenarios']:
   key=v+('_standard_ata' if setup else '_existing_accounts');dest=folder/f'{key}.json'
   if dest.exists():results[key]=read(dest);continue
   pulse('replaying',book=key,coins=len(use),cutoff=m['cutoff'])
   report,rs,t=g.replay.simulate(use,p,1,m['cutoff'],setup)
   report.update(variant='Zeta 1.0' if v=='original' else 'Zeta 3.0 '+v,weighting_variant=v,cutoff_source='fixed Aug23 development top-2% threshold')
   if not report['cash_reconciled']:raise ValueError('Cash reconciliation failed')
   write(folder/f'{key}_trades.json',rs);np.savez_compressed(folder/f'{key}_timeline.npz',timeline=t);write(dest,report);results[key]=report
 write(folder/'results.json',results);return results

def reconcile(rows,results):
 summaries={};tapes={}
 for key,report in results.items():
  pulse('verifying_cash_fees_and_cashback',book=key)
  rs=read(OUT/'replay'/f'{key}_trades.json');cs=[r for r in rs if r['status']=='closed'];us=[r for r in rs if r['status']=='unresolved_exit_inventory_retained'];fs=[r for r in rs if r['status']=='failed_slippage'];events=[];shared={};credit={};fees=Counter()
  for r in cs+us:events.extend([(r['entry_at'],0,rows[r['coin']]['mint'],r['lot'],r),(r['exit_at'],1,rows[r['coin']]['mint'],r['lot'],r)])
  for t,kind,_,lot,r in sorted(events,key=lambda x:x[:4]):
   ci=r['coin']
   if ci not in tapes:
    with np.load(OUT/'tapes'/f"{rows[ci]['mint']}.npz") as z:tapes[ci]={k:z[k] for k in ('times','valid','pools')}
   z=tapes[ci];j=int(np.searchsorted(z['times'],t-rows[ci]['start'],side='right')-1)
   if j<0 or not z['valid'][j]:raise ValueError('Historical state missing')
   h=Pool(*map(int,z['pools'][j]))
   if ci not in shared:shared[ci]=SharedPool(h)
   else:shared[ci].update(h)
   pool=shared[ci]
   if kind==1 and r['status']!='closed':
    try:pool.sell(lot)
    except ValueError:continue
    else:raise ValueError('Unresolved exit unexpectedly fillable')
   state=pool.state()
   if kind==0:
    net=r['budget']*10000//(10000+sum(state.rates));net-=max(0,net+sum(fee(net,b) for b in state.rates)-r['budget'])
    tokens,spent,_=pool.buy(lot,r['budget']);assert tokens==r['tokens'] and spent==r['spent'];anchor=net;credit[lot]=0
   else:
    anchor=state.reserve*r['tokens']//(state.base+r['tokens']);proceeds,_=pool.sell(lot);assert proceeds==r['proceeds']
   for name,b in zip(('lp','protocol','creator','cashback'),state.rates):fees[name]+=fee(anchor,b)
   credit[lot]+=fee(anchor,state.cashback)
  net=sum(r.get('net_lamports',0) for r in rs);usd=sum(r.get('net_usd',0) for r in rs);deposit=sum(r['actual_setup'] for r in cs+us)
  assert net==round(report['realized_net_sol']*1e9)
  np.testing.assert_allclose(usd,report['realized_net_usd_entry_fx'],atol=1e-8)
  assert (2*len(cs)+len(fs)+len(us))*g.replay.FEE==round(report['network_fees_sol']*1e9)
  assert deposit==round(report['deposits_sol']*1e9)
  assert round(report['ending_cash_sol']*1e9)+deposit+sum(r['spent']+g.replay.FEE for r in us)-round(report['initial_sol']*1e9)==net
  assert len(cs)==report['counts'].get('closed',0) and len(us)==report['unresolved_positions']
  with np.load(OUT/'replay'/f'{key}_timeline.npz') as z:tl=z['timeline']
  if len(tl):
   assert int(tl[-1,1])==round(report['ending_cash_sol']*1e9);assert int(tl[-1,3])==net
   dd=np.maximum.accumulate(np.r_[round(report['initial_sol']*1e9),tl[:,5]])[1:]-tl[:,5];assert int(dd.max())==round(report['max_cost_book_drawdown_sol']*1e9)
  cb=sum(credit[r['lot']] for r in cs);cbu=sum(credit[r['lot']] for r in us);cbusd=sum(credit[r['lot']]*r['fx']/1e9 for r in cs)
  assert cb+cbu==fees['cashback']
  econ=np.array([(r['net_lamports']+credit[r['lot']])/r['spent'] for r in cs]);positive=econ[econ>0];negative=econ[econ<0]
  contribution=Counter()
  for r in cs:contribution[r['coin']]+=r['net_usd']+credit[r['lot']]*r['fx']/1e9
  summaries[key]=dict(cash_pnl_sol=net/1e9,cash_pnl_usd_entry_fx=usd,closed_cashback_accrual_sol=cb/1e9,closed_cashback_accrual_usd_entry_fx=cbusd,unresolved_cashback_accrual_sol=cbu/1e9,pnl_including_unclaimed_closed_cashback_sol=(net+cb)/1e9,pnl_including_unclaimed_closed_cashback_usd_entry_fx=usd+cbusd,cash_ev_usd_per_closed=usd/len(cs) if cs else None,accrual_ev_usd_per_closed=(usd+cbusd)/len(cs) if cs else None,accrual_win_rate=float((econ>0).mean()) if cs else None,accrual_average_winner=float(positive.mean()) if len(positive) else None,accrual_average_loser=float(negative.mean()) if len(negative) else None,closed_coins=len({r['coin'] for r in cs}),fee_components_lamports=dict(fees),counts=report['counts'],worst_cash_return=min((r['return_value'] for r in cs),default=None),closed_contribution_usd_by_coin={rows[k]['mint']:v for k,v in contribution.items()},claim_fees_not_modeled=True,cashback_claimed=0)
 write(OUT/'CASHBACK_RECONCILIATION.json',dict(books=summaries,interpretation='Unclaimed cashback accrual is separate from cash and not reinvested. Fixed original admission path; actual claims, costs and eligibility not validated. Unresolved inventory excluded from realized PnL. USD uses entry-day historical FX.'))
 write(OUT/'VERIFICATION.json',dict(at=time.time(),coins=1000,books=len(results),all_trade_cash_deposit_network_fee_sums_verified=True,all_shared_pool_fill_cashback_sums_verified=True,all_timeline_endpoints_drawdowns_verified=True,model_prediction_input_hashes_verified=True,scope='Previously exposed Genesis; computational and accounting validation only',results_sha256=sha(OUT/'replay/results.json'),cashback_sha256=sha(OUT/'CASHBACK_RECONCILIATION.json')))
 return summaries

def plot(results):
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 fig,axes=plt.subplots(2,1,figsize=(11,8),sharex=True);origin=min(r['start'] for r in read(OUT/'cohort.json'));colors={'original':'#543078','equal_coin':'#b56ad4','unnormalized':'#ed62a5'}
 for key,r in results.items():
  with np.load(OUT/'replay'/f'{key}_timeline.npz') as z:t=z['timeline']
  if not len(t):continue
  ix=np.unique(np.r_[np.arange(0,len(t),max(1,len(t)//10000)),len(t)-1]);x=(t[ix,0]-origin)/3600;c=colors[r['weighting_variant']];style='-' if r['setup_lamports_per_new_coin'] else '--';fx=r['initial_fx']/1e9
  axes[0].plot(x,t[ix,3]*fx,color=c,ls=style,label=key)
  dd=np.maximum.accumulate(np.r_[round(r['initial_sol']*1e9),t[:,5]])[1:]-t[:,5];axes[1].plot(x,dd[ix]*fx,color=c,ls=style)
 axes[0].set(title='Genesis: development top-2% cutoffs; $1 tickets, $100 cash/cap',ylabel='Cash PnL (USD at initial FX)');axes[1].set(ylabel='Cost-book drawdown (USD)',xlabel='Hours from Genesis cohort start')
 for ax in axes:ax.grid(alpha=.2)
 axes[0].legend(fontsize=8);fig.tight_layout();fig.savefig(OUT/'replay/pnl_drawdown.png',dpi=150);plt.close(fig)

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);write(OUT/'process.json',dict(at=time.time(),pid=os.getpid(),argv=sys.argv))
  try:
   if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local space below 10 GiB')
   rows=read(g.TAPES/'cohort.json');spec=initialize(rows)
   # Reuse existing validation, directing only its progress outputs to this new run.
   original_out=g.OUT;g.OUT=OUT
   try:g.validate(rows)
   finally:g.OUT=original_out
   run_books(rows,spec,20);results=run_books(rows,spec);reconcile(rows,results);plot(results)
   write(OUT/'COMPLETE.json',dict(at=time.time(),coins=1000,books=6,protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),verification_sha256=sha(OUT/'VERIFICATION.json')));pulse('complete',coins=1000,books=6)
  except Exception as e:
   write(OUT/'ERROR.json',dict(at=time.time(),error=str(e),traceback=traceback.format_exc()));pulse('error',error=str(e));raise
if __name__=='__main__':main()
