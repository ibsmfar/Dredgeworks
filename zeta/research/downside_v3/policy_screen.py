"""Local score-band diagnostic and sidecar cashback audit; never selects a policy.

Development lacks chronological reserve tapes. Independent cached outcomes are
explicitly not shared-cash replay, and cannot pass the proposed acceptance gate.
"""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import sys,time,math,fcntl,traceback,json
from pathlib import Path
from collections import Counter
import numpy as np
import lightgbm as lgb
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pool import Pool,SharedPool,fee
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha
OUT=ROOT/'zeta/generated/zeta_policy_screen_20261010_v1'
MODELS=g.MODELS

def pulse(stage,**kw):
 d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw);write(OUT/'status.json',d);print(d,flush=True)

def cashback():
 rows=read(g.TAPES/'cohort.json');reports={};verified_tapes={}
 for folder in [g.OUT,ROOT/'zeta/generated/genesis_zeta_1_baseline_audit_20261010_v1']:
  for key,old in read(folder/'replay/results.json').items():
   pulse('cashback_reconciliation',book=key)
   path=folder/'replay'/f'{key}_trades.json';rs=read(path);cs=[r for r in rs if r['status']=='closed'];us=[r for r in rs if r['status']=='unresolved_exit_inventory_retained'];events=[]
   for r in cs+us:
    events.extend([(r['entry_at'],0,rows[r['coin']]['mint'],r['lot'],r),(r['exit_at'],1,rows[r['coin']]['mint'],r['lot'],r)])
   events.sort(key=lambda x:x[:4]);tapes={};pools={};accrual={};components=Counter();checks=0
   for t,kind,_,lot,r in events:
    ci=r['coin'];p=g.local(g.TAPES/'tapes'/f"{rows[ci]['mint']}.npz")
    if ci not in tapes:
     meta=read(p.with_suffix('.json'))
     if p not in verified_tapes:
      if sha(p)!=meta['sha256']:raise ValueError('Tape digest mismatch')
      verified_tapes[p]=meta['sha256']
     with np.load(p) as z:tapes[ci]={k:z[k] for k in ('times','valid','pools')}
    z=tapes[ci];j=int(np.searchsorted(z['times'],t-rows[ci]['start'],side='right')-1)
    if j<0 or not z['valid'][j]:raise ValueError('Unknown reconstructed historical state')
    h=Pool(*map(int,z['pools'][j]))
    if ci not in pools:pools[ci]=SharedPool(h)
    else:pools[ci].update(h)
    pool=pools[ci]
    if kind==1 and r['status']!='closed':
     try:pool.sell(lot)
     except ValueError:continue
     else:raise ValueError('Unresolved exit became fillable')
    state=pool.state()
    if kind==0:
     net=r['budget']*10000//(10000+sum(state.rates));net-=max(0,net+sum(fee(net,b) for b in state.rates)-r['budget'])
     tokens,spent,_=pool.buy(lot,r['budget'])
     if tokens!=r['tokens'] or spent!=r['spent']:raise ValueError('Buy reconstruction mismatch')
     accrual[lot]=fee(net,state.cashback)
     for name,b in zip(('lp','protocol','creator','cashback'),state.rates):components['buy_'+name]+=fee(net,b)
    elif r['status']=='closed':
     gross=state.reserve*r['tokens']//(state.base+r['tokens']);proceeds,_=pool.sell(lot)
     if proceeds!=r['proceeds']:raise ValueError('Sell reconstruction mismatch')
     accrual[lot]+=fee(gross,state.cashback)
     for name,b in zip(('lp','protocol','creator','cashback'),state.rates):components['sell_'+name]+=fee(gross,b)
     checks+=1
    else:
     try:pool.sell(lot)
     except ValueError:pass
     else:raise ValueError('Unresolved exit became fillable')
   cash_sol=sum(r.get('net_lamports',0) for r in rs)/1e9;cash_usd=sum(r.get('net_usd',0) for r in rs)
   np.testing.assert_allclose(cash_sol,old['realized_net_sol'],atol=1e-12)
   np.testing.assert_allclose(cash_usd,old['realized_net_usd_entry_fx'],atol=1e-8)
   closed_accrual=sum(accrual[r['lot']] for r in cs)/1e9;closed_usd=sum(accrual[r['lot']]*r['fx']/1e9 for r in cs)
   open_accrual=sum(accrual[r['lot']] for r in us)/1e9;open_usd=sum(accrual[r['lot']]*r['fx']/1e9 for r in us)
   reports[key]=dict(closed=checks,unresolved=len(us),cash_pnl_sol=cash_sol,cash_pnl_usd_entry_fx=cash_usd,accrued_cashback_closed_sol=closed_accrual,accrued_cashback_closed_usd_entry_fx=closed_usd,accrued_cashback_unresolved_sol=open_accrual,accrued_cashback_unresolved_usd_entry_fx=open_usd,closed_pnl_including_unclaimed_accrual_sol=cash_sol+closed_accrual,closed_pnl_including_unclaimed_accrual_usd_entry_fx=cash_usd+closed_usd,cash_ev_usd_per_closed=cash_usd/checks,accrual_ev_usd_per_closed=(cash_usd+closed_usd)/checks,fee_components_lamports=dict(components),records_sha256=sha(path),cashback_claimed=0,claim_fees_not_modeled=True)
 write(OUT/'CASHBACK_RECONCILIATION.json',dict(books=reports,verified_tape_hashes={str(k):v for k,v in verified_tapes.items()},interpretation='Sidecar accrual accounting holds original trades, cash admission and overlays fixed. Accrual is not cash, is not reinvested, and successful claims/account eligibility are not simulated. No unresolved liquidation, claims or cash-flow edits. Different claim timing could change chronological admissions.'))
 return reports

def development():
 spec=read(MODELS/'PROTOCOL.json');rows=[r for r in spec['cohorts']['selection'] if r['day']=='2026-08-23'];models={};modelhashes={}
 for v in ['original','equal_coin','unnormalized']:
  p=g.local(spec['original_model'] if v=='original' else MODELS/v/'model.txt');expected=spec['original']['model_sha256'] if v=='original' else read(MODELS/v/'TRAINED.json')['model_sha256']
  if sha(p)!=expected:raise ValueError('Model digest mismatch')
  models[v]=lgb.Booster(model_file=str(p));modelhashes[v]=expected
 scores={v:[] for v in models};ys=[];ids=[];returns=[];statuses=[];costs=[];fxs=[];inputs=[];missing=[];schema='v1_observed_mean_proxy_'
 for ci,row in enumerate(rows):
  source=g.local(ROOT/'zeta/generated/zeta_scale_20261003_v1/coins'/f"{row['mint']}.npz");cache=g.local(ROOT/'zeta/generated/zeta_v2_setup/coins'/source.name)
  if sha(source)!=row['sha256']:raise ValueError('Development source digest mismatch')
  if not cache.exists():missing.append(row['mint']);continue
  meta=read(cache.with_suffix('.json'))
  if sha(cache)!=meta['sha256']:raise ValueError('Execution outcome cache digest mismatch')
  with np.load(source) as z,np.load(cache) as c:
   for field in ('x','k','age'):np.testing.assert_array_equal(z[field],c[field])
   active=z['k']==0
   for v,model in models.items():scores[v].append(model.predict(z['x'][active],num_threads=2))
   ys.append(z['barrier'][active]);ids.append(np.full(int(active.sum()),ci,np.int32));returns.append(c[schema+'net_return'][active]);statuses.append(c[schema+'status'][active]);costs.append(c[schema+'cost'][active]);fxs.append(np.full(int(active.sum()),meta['fx']))
  inputs.append(dict(mint=row['mint'],source_sha256=row['sha256'],outcome_sha256=meta['sha256']))
  if (ci+1)%40==0:pulse('scoring_development',coins=ci+1,total=len(rows))
 y=np.concatenate(ys);coin=np.concatenate(ids);ret=np.concatenate(returns);status=np.concatenate(statuses);cost=np.concatenate(costs);fx=np.concatenate(fxs);policies=[]
 for v,parts in scores.items():
  p=np.concatenate(parts);np.savez_compressed(OUT/f'{v}_development_predictions.npz',p=p,coin=coin)
  for fraction in [.20,.10,.05,.02]:
   n=math.ceil(len(p)*fraction);cut=float(np.partition(p,len(p)-n)[len(p)-n]);mask=p>=cut;closed=mask&(status==0);failed=mask&(status==1);unknown=mask&~np.isin(status,[0,1]);known=closed|failed
   r=ret[closed];w=r[r>0];l=r[r<=0];dollars=ret[closed]*cost[closed]*fx[closed]/1e9
   failure_dollars=-10000*fx[failed]/1e9
   per_coin_tp=per_coin_calls=0.
   for ci in np.unique(coin):
    ix=coin==ci;per_coin_tp+=float(np.sum(mask[ix]*y[ix]))/int(ix.sum());per_coin_calls+=float(np.sum(mask[ix]))/int(ix.sum())
   policies.append(dict(model=v,top_fraction=fraction,cutoff=cut,signals=int(mask.sum()),actual_fraction=float(mask.mean()),called_coins=len(np.unique(coin[mask])),original_label_precision_row=float(y[mask].mean()),original_label_precision_equal_coin=per_coin_tp/per_coin_calls,independent_closed=int(closed.sum()),closed_coins=len(np.unique(coin[closed])),failed_buys=int(failed.sum()),unknown_or_nonfillable=int(unknown.sum()),known_coverage=float(known.sum()/mask.sum()),realized_win_rate=float((r>0).mean()) if len(r) else None,mean_winner=float(w.mean()) if len(w) else None,mean_loser=float(l.mean()) if len(l) else None,mean_closed_net_return=float(r.mean()) if len(r) else None,independent_net_usd_per_closed_including_failed_overhead=float((dollars.sum()+failure_dollars.sum())/len(r)) if len(r) else None,independent_candidate_sum_usd=float(dollars.sum()+failure_dollars.sum()),worst_return=float(r.min()) if len(r) else None,p05_return=float(np.quantile(r,.05)) if len(r) else None,loss_below_20pct=int((r<-.20).sum()),concentration_largest_closed_coin_share=max(Counter(coin[closed]).values())/len(r) if len(r) else None,acceptance_gate='NOT EVALUATED: independent overlapping candidates, no shared cash or multi-lot overlay, cashback components unavailable'))
 report=dict(development_day='2026-08-23',retained_development_coins=len(rows),scored_coins=len(inputs),missing_execution_caches=missing,active_signal_rows=len(y),models_sha256=modelhashes,inputs=inputs,policies=policies,selection_performed=False,chronological_replay_performed=False,fresh_evaluation_performed=False,limitations=['Previously exposed development cohort, not independent confirmation.','Outcome caches price each candidate independently, including own single-lot overlay only.','No chronological shared $100 cash/capacity/account-deposit admission.','Cached outcomes do not retain cashback components; no assumed zero cashback or estimated credit.','Nonfillable and unknown outcomes explicitly retained outside conditional payoff estimates.','Candidate sum USD is not portfolio PnL and overlap can dominate.'])
 write(OUT/'DEVELOPMENT_DIAGNOSTIC.json',report)
 return report

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);write(OUT/'process.json',dict(pid=os.getpid(),argv=sys.argv,at=time.time()))
  try:
   write(OUT/'PROTOCOL.json',dict(at=time.time(),source_sha256=sha(__file__),top_fractions=[.20,.10,.05,.02],development_day='2026-08-23',screen_gate=dict(mean_net_return=.01,closed_trades=200,distinct_coins=30),local_only=True,external_drive_access=False,no_retraining=True,no_saved_model_or_policy_changes=True,selection_blocked='Chronological development reserve/fee tapes absent; user prohibits external archive access.',fresh_test_blocked='No verified unexposed chronological executable cohort available locally.'))
   cashback();development();write(OUT/'DIAGNOSTIC_COMPLETE.json',dict(at=time.time(),cashback_sha256=sha(OUT/'CASHBACK_RECONCILIATION.json'),diagnostic_sha256=sha(OUT/'DEVELOPMENT_DIAGNOSTIC.json'),policy_selected=False))
   pulse('diagnostic_complete_policy_selection_blocked')
  except Exception as e:
   write(OUT/'ERROR.json',dict(at=time.time(),error=str(e),traceback=traceback.format_exc()));raise
if __name__=='__main__':main()
