"""Read-only audit of the frozen transaction model. No fitting or policy search."""
import json
from pathlib import Path
import numpy as np
from core.ml.barrier_metrics import weights,decision
from core.util.research_io import sha,write
ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1'
HISTORY=ROOT/'alpha/generated/barrier_history_20261002_v1'
OUT=ROOT/'alpha/generated/zeta_research_20261003'

def run():
 OUT.mkdir(exist_ok=True);proto=json.loads((BASE/'protocol.json').read_text());r=json.loads((HISTORY/'results.json').read_text())['transaction'];policy=json.loads((HISTORY/'frozen_policies.json').read_text())['policies']['transaction']['0.5']
 result=dict(model=str(HISTORY/'transaction.txt'),model_sha256=sha(HISTORY/'transaction.txt'),cutoff=policy['cutoff'],features=json.loads((HISTORY/'feature_names.json').read_text())['transaction'],splits={})
 for split,rows in proto['splits'].items():
  d=dict(np.load(BASE/f'{split}.npz'));active=d['k']==0;quiet=d['k']==1;counts=np.bincount(d['ids'][active],minlength=len(rows));pos=np.bincount(d['ids'][active],weights=d['barrier'][active],minlength=len(rows)).astype(int)
  result['splits'][split]=dict(coins=len(rows),active_rows=int(active.sum()),quiet_rows=int(quiet.sum()),active_rows_per_coin=np.quantile(counts,[0,.25,.5,.75,1]).tolist(),under5_active_rows=int((counts<5).sum()),no_active_positive_coins=int((pos==0).sum()),quiet_positive_prevalence_equal_coin=r[split]['quiet']['prevalence'],active_positive_prevalence_equal_coin=r[split]['scores']['prevalence'],time_bounds=[min(row['start'] for row in rows),max(row['end'] for row in rows)],days=sorted({row['day'] for row in rows}))
 d=dict(np.load(BASE/'later_validation.npz'));p=np.load(HISTORY/'transaction_predictions.npz')['p'];active=d['k']==0;y=d['barrier'];cut=policy['cutoff'];pred=p>=cut
 observed=decision(d,y,p,cut)
 for k in ('precision','recall','f1','confusion_counts'):np.testing.assert_allclose(observed[k],r['later_validation']['policies']['0.5'][k])
 cm=np.array(observed['confusion_counts']);tn,fp,fn,tp=cm.ravel();result['headline']=dict(equal_coin=observed,raw=dict(precision=float(tp/(tp+fp)),recall=float(tp/(tp+fn)),f1=float(2*tp/(2*tp+fp+fn))))
 coinrows=[];w=weights(d,0);w/=w.sum();cms=[]
 for i,row in enumerate(proto['splits']['later_validation']):
  m=active&(d['ids']==i);cm=np.bincount(2*y[m]+pred[m],weights=w[m],minlength=4).reshape(2,2);cms.append(cm)
  called=np.flatnonzero(m&pred);episodes=0;last=-float('inf')
  for j in called:
   if d['age'][j]>=last+300:episodes+=1;last=d['age'][j]
  coinrows.append(dict(mint=row['mint'],day=row['day'],active_rows=int(m.sum()),called_rows=len(called),nonoverlap_300s_call_windows=episodes))
 result['call_concentration']=dict(called_rows=sum(v['called_rows'] for v in coinrows),nonoverlap_300s_windows=sum(v['nonoverlap_300s_call_windows'] for v in coinrows),note='Greedy 300s spacing from each first call; descriptive redundancy count only, not a trading policy or profitability estimate.')
 rng=np.random.default_rng(322);cm=np.asarray(cms);sample=rng.integers(0,len(cm),(2000,len(cm)));sums=cm[sample].sum(1);tp=sums[:,1,1];fp=sums[:,0,1];fn=sums[:,1,0]
 result['conditional_coin_bootstrap95']={k:np.quantile(v,[.025,.975]).tolist() for k,v in dict(precision=tp/(tp+fp),recall=tp/(tp+fn),f1=2*tp/(2*tp+fp+fn)).items()}
 result['bootstrap_limitations']='Fixed model/policy; excludes training, day, selection and multiple-trial uncertainty. 4 later days only.'
 result['day_slices']={k:v['policies']['0.5'] for k,v in r['later_validation']['slices'].items() if k.startswith('2026')}
 result['age_slices']={k:r['later_validation']['slices'][k]['policies']['0.5'] for k in ('under2m','2to10m','over10m')}
 write(OUT/'audit.json',result);write(OUT/'later_coin_support.json',coinrows)
 print(json.dumps({k:v for k,v in result.items() if k not in ('features','day_slices','age_slices','headline')},indent=2));print('RAW',result['headline']['raw'])
if __name__=='__main__':run()
