"""One-time frozen reserved-day evaluation; never fit or select cutoffs."""
import sys,os,time,fcntl,subprocess
from pathlib import Path
from . import scale as s
ROOT=s.ROOT;OUT=ROOT/'alpha/generated/zeta_unseen_20261004_v1';TUNE=ROOT/'alpha/generated/zeta_tune_20261004_v1';SCALE=s.OUT;OLD=s.OLD

def freeze():
 OUT.mkdir(exist_ok=True)
 if (OUT/'protocol.json').exists():return
 candidates=s.read(OLD/'candidates.json')['test'];prior=s.read(SCALE/'cohort.json');seen={r['mint'] for rows in prior.values() for r in rows};assert not any(ws[0]['mint'] in seen for vv in candidates.values() for ws in vv)
 frozen=s.read(TUNE/'FINAL_FROZEN.json');assert s.sha(TUNE/'model.txt')==frozen['model_sha256']
 baseline=s.read(SCALE/'fits/5000/COMPLETE.json')
 p=dict(evaluation=candidates,original200=[],features=s.read(SCALE/'protocol.json')['features'],target=1000,per_day=250,selection='Existing outcome-blind candidate order; first250 eligible per day. Same SOL/opening-size/data-integrity rules as scaling. Unreadable shard substitutions same day only, documented.',models={'tuned5000':dict(path=str(TUNE/'model.txt'),sha256=frozen['model_sha256'],cutoff=frozen['policies']['0.5']['cutoff']),'fixed5000':dict(path=str(SCALE/'fits/5000/model.txt'),sha256=s.sha(SCALE/'fits/5000/model.txt'),cutoff=baseline['policy']['cutoff'])},at=time.time(),no_selection=True)
 s.write(OUT/'protocol.json',p);s.write(OUT/'cohort.json',{'evaluation':[]});s.write(OUT/'exclusions.json',[]);s.write(OUT/'frozen_selection.json',p['models'])

def prepare():
 from alpha.gru.cohort_preflight import reference
 for day in s.read(OUT/'protocol.json')['evaluation']:reference(day,OUT)
 s.OUT=OUT;s.OLD=OUT;s.prepare('evaluation',1000)

def evaluate():
 import numpy as np,lightgbm as lgb
 from sklearn.metrics import precision_recall_fscore_support,log_loss
 from alpha.barrier_lightgbm.small_trial import weights,scores,decision
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 s.OUT=OUT;d,rows=s.load('evaluation');assert len(rows)==1000;p=s.read(OUT/'protocol.json');a=d['k']==0;y=d['barrier'];w=weights(d,0);w/=w.sum();ids=d['ids'][a];counts=np.bincount(ids,minlength=1000);assert (counts>0).all();results={};draws={};boot=np.random.default_rng(20261004).integers(0,1000,(1000,1000))
 for name,m in p['models'].items():
  assert s.sha(m['path'])==m['sha256'];q=lgb.Booster(model_file=m['path']).predict(d['x'],num_threads=2);np.savez_compressed(OUT/(name+'_predictions.npz'),p=q);r=scores(d,y,q);r.update(decision(d,y,q,m['cutoff']));pr,rc,ff,_=precision_recall_fscore_support(y[a],q[a]>=m['cutoff'],sample_weight=w[a],zero_division=0)
  for k,v in [('precision',pr),('recall',rc),('f1',ff)]:np.testing.assert_allclose(v,r[k],atol=1e-10)
  assert abs(log_loss(y[a],q[a],sample_weight=w[a])-r['log_loss'])<1e-10
  cm=np.zeros((1000,4));np.add.at(cm,(ids,2*y[a]+(q[a]>=m['cutoff'])),1/counts[ids]);tn,fp,fn,tp=cm[boot].mean(1).T;draws[name]=dict(precision=tp/(tp+fp),recall=tp/(tp+fn),f1=2*tp/(2*tp+fp+fn));r['bootstrap95']={k:np.quantile(v,[.025,.975]).tolist() for k,v in draws[name].items()};r['days']={}
  for day in p['evaluation']:
   mask=np.isin(d['ids'],[i for i,z in enumerate(rows) if z['day']==day]);dd={k:v[mask] for k,v in d.items()};r['days'][day]=decision(dd,dd['barrier'],q[mask],m['cutoff'])
  results[name]=r
 s.write(OUT/'results.json',results);s.write(OUT/'paired_differences.json',{k:np.quantile(draws['tuned5000'][k]-draws['fixed5000'][k],[.025,.5,.975]).tolist() for k in draws['tuned5000']})
 fig,axs=plt.subplots(1,3,figsize=(12,4))
 for ax,key in zip(axs,['precision','recall','f1']):ax.bar(list(results),[r[key][1] for r in results.values()],color=['#e83e8c','#8950b5']);ax.set(title=key,ylim=(0,1))
 fig.tight_layout();fig.savefig(OUT/'performance.png',dpi=150);plt.close(fig)
 lines=['# Fresh reserved-day Zeta evaluation','','Active equal-coin metrics;1,000 coins,250 each Aug30–Sep2. Models and cutoffs frozen before labels opened. No retraining or cutoff selection.','','| Model | Precision | Recall | F1 | Loss |','|---|---:|---:|---:|---:|']
 for n,r in results.items():lines.append(f"| {n} | {r['precision'][1]:.2%} | {r['recall'][1]:.2%} | {r['f1'][1]:.4f} | {r['log_loss']:.4f} |")
 lines+=['','![Performance](performance.png)','','Coin-bootstrap intervals and day slices in results.json. Conditional on these four days; not executable trading returns. Exclusions and substitutions are recorded separately.'];(OUT/'REPORT.md').write_text('\n'.join(lines));s.write(OUT/'EVALUATED.json',dict(at=time.time(),independent_metrics_verified=True,visual_pending=True))

def main():
 freeze();lock=open(OUT/'run.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 stage=sys.argv[1]
 if stage=='prepare':prepare()
 elif stage=='evaluate':evaluate()
 elif stage=='supervisor':
  # Parent lock is separate from child stage locks.
  fcntl.flock(lock,fcntl.LOCK_UN)
  supervisor=open(OUT/'supervisor.lock','w');fcntl.flock(supervisor,fcntl.LOCK_EX|fcntl.LOCK_NB)
  for env,stage,done in [('.venv-rl','prepare','prepare_evaluation_1000.done'),('.venv-ml','evaluate','EVALUATED.json')]:
   if not (OUT/done).exists():subprocess.run([str(ROOT/env/'bin/python'),'-u','-m','alpha.zeta.unseen',stage],cwd=ROOT,check=True)
if __name__=='__main__':main()
