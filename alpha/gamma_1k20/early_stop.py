"""Earlier-validation stopping only; same rows/features/tree settings as fixed run."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='2'
import json,time,fcntl
from pathlib import Path
import numpy as np
import lightgbm as lgb
from sklearn.metrics import log_loss,precision_recall_fscore_support,confusion_matrix,precision_recall_curve
from alpha.barrier_lightgbm.small_trial import sha,write,weights,scores,thresholds,decision
ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/'alpha/generated/gamma_1k_20bars_20261003_v1'
OUT=ROOT/'alpha/generated/gamma_1k20_earlystop_20261003_v1'

def run():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);assert not (OUT/'model.txt').exists(),'Already fitted'
  source=json.loads((SOURCE/'protocol.json').read_text());hashes=json.loads((SOURCE/'data_checksums.json').read_text());data={}
  for s,h in hashes.items():
   assert sha(SOURCE/f'{s}.npz')==h;data[s]=dict(np.load(SOURCE/f'{s}.npz'))
  write(OUT/'protocol.json',dict(source=str(SOURCE),source_sha256=sha(SOURCE/'protocol.json'),data_sha256=hashes,parameters=source['parameters'],features=source['features'],max_rounds=274,patience=30,min_delta=0,selection='Minimum equal-coin binary log loss on earlier round_selection only; later data not used for stopping. Prior development results already exposed.',threshold_policy='Unchanged earlier threshold selection; no support relaxation',new_fits=1,reserved_labels_loaded=False,code_sha256=sha(Path(__file__))))
  train=data['train'];val=data['round_selection'];w=weights(train);w*=len(w)/w.sum();wv=weights(val);wv*=len(wv)/wv.sum()
  ds=lgb.Dataset(train['x'],label=train['barrier'],weight=w,feature_name=source['features']);vs=lgb.Dataset(val['x'],label=val['barrier'],weight=wv,reference=ds)
  hist={};model=lgb.train(dict(source['parameters'],metric='binary_logloss'),ds,num_boost_round=274,valid_sets=[ds,vs],valid_names=['train','round_selection'],callbacks=[lgb.record_evaluation(hist),lgb.early_stopping(30,first_metric_only=True),lgb.log_evaluation(25)])
  model.save_model(str(OUT/'model.txt'));write(OUT/'boosting_curve.json',hist)
  fixed=lgb.Booster(model_file=str(SOURCE/'gamma.txt'))
  # Verify deterministic prefix: stopping is the only changed training behavior.
  p=model.predict(val['x']);np.testing.assert_array_equal(p,fixed.predict(val['x'],num_iteration=model.best_iteration))
  sel=data['threshold_selection'];policy=thresholds(sel,model.predict(sel['x']),source['splits']['threshold_selection'],'barrier')
  write(OUT/'frozen_policy.json',dict(time=time.time(),rounds=model.best_iteration,policy=policy,later_scored=False))
  results={};checks=[]
  for s,d in data.items():
   p=model.predict(d['x']);np.savez_compressed(OUT/f'{s}_predictions.npz',p=p)
   r=dict(scores=scores(d,d['barrier'],p),policies={f:decision(d,d['barrier'],p,v['cutoff']) for f,v in policy.items() if v['attainable']})
   ww=weights(d);np.testing.assert_allclose(log_loss(d['barrier'],p,sample_weight=ww),r['scores']['log_loss'],atol=1e-10)
   for v in [r['scores'],*r['policies'].values()]:
    pred=p>=v['cutoff'];pr,re,f,_=precision_recall_fscore_support(d['barrier'],pred,labels=[0,1],sample_weight=ww,zero_division=0)
    np.testing.assert_allclose([pr,re,f],[v['precision'],v['recall'],v['f1']],atol=1e-10)
    np.testing.assert_allclose(confusion_matrix(d['barrier'],pred,labels=[0,1],sample_weight=ww/ww.sum()),v['confusion_equal_coin'],atol=1e-10)
   results[s]=r;checks.append(dict(split=s,passed=True))
  write(OUT/'results.json',results);write(OUT/'checks.json',dict(independent_metrics=checks,deterministic_prefix_matches=True))
  old=json.loads((SOURCE/'results.json').read_text())['gamma'];d=data['later_validation'];preds={'274 rounds':np.load(SOURCE/'gamma_later_validation_predictions.npz')['p'],f'{model.best_iteration} rounds':np.load(OUT/'later_validation_predictions.npz')['p']}
  losses=[]
  for p in preds.values():
   q=np.clip(p,1e-15,1-1e-15);l=-d['barrier']*np.log(q)-(1-d['barrier'])*np.log1p(-q);losses.append(np.array([l[d['ids']==i].mean() for i in np.unique(d['ids'])]))
  delta=losses[1]-losses[0];rng=np.random.default_rng(901);sample=rng.integers(0,len(delta),(2000,len(delta)))
  ci=dict(mean=float(delta.mean()),interval95=np.quantile(delta[sample].mean(1),[.025,.975]).tolist(),scope='Paired coins conditional on frozen models; excludes training/day uncertainty')
  write(OUT/'paired_loss_uncertainty.json',ci)
  plot(data,preds,hist,model.best_iteration,old,results)
  lines=['# Gamma: early stopping with unchanged 20-bar features','',f'Earlier validation selected **{model.best_iteration} rounds**. Patience30, maximum274, all other settings unchanged. Deterministic predictions match the same prefix of the saved274-round model exactly. No reserved labels or new context features.',
         '', '| Model | Train loss | Later loss | Gain AP | Gain precision | Gain recall | Gain F1 |','|---|---:|---:|---:|---:|---:|---:|']
  for name,r in [('274 rounds',old),(f'{model.best_iteration} rounds',results)]:
   v=r['later_validation']['scores'];lines.append(f"| {name} | {r['train']['scores']['log_loss']:.4f} | {v['log_loss']:.4f} | {v['average_precision']:.4f} | {v['precision'][1]:.1%} | {v['recall'][1]:.1%} | {v['f1'][1]:.4f} |")
  lines+=['','Same later rows, equal-coin weights and fixed0.50 probability cutoff above. This is not a selected50%-precision policy. Complete metrics and earlier-selected policies are saved separately.',
          '',f'Paired early-minus-fixed probability loss: {ci}. Negative favors stopping earlier.',
          '', 'No later-data round/cutoff selection. Earlier validation and later development have already been examined in prior experiments; this is exploratory, not an untouched test. Stopping reduces fitting without proving current history is sufficient. Broader context is not implemented in this isolated comparison.',
          '', '![Learning and precision-recall](comparison.png)','', '![Confusion and probabilities](decisions.png)']
  (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n');print('\n'.join(lines[:11]))
  write(OUT/'COMPLETE.json',dict(time=time.time(),best_iteration=model.best_iteration,model_sha256=sha(OUT/'model.txt'),new_fits=1,reserved_labels_loaded=False))

def plot(data,preds,hist,best,old,new):
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 colors=['#7547b5','#dc58a7'];fig,axes=plt.subplots(1,2,figsize=(11,4));d=data['later_validation'];w=weights(d)
 for (name,v),c in zip(hist.items(),colors):axes[0].plot(np.arange(1,len(v['binary_logloss'])+1),v['binary_logloss'],label=name,color=c)
 axes[0].axvline(best,color='gray',ls='--');axes[0].set(xlabel='Round',ylabel='Probability loss',title='Early stopping on earlier validation');axes[0].legend()
 for (name,p),c in zip(preds.items(),colors):
  pr,re,_=precision_recall_curve(d['barrier'],p,sample_weight=w);axes[1].plot(re,pr,label=name,color=c)
 axes[1].set(xlabel='Gain recall',ylabel='Gain precision',title='Same later origins');axes[1].legend();fig.tight_layout();fig.savefig(OUT/'comparison.png',dpi=140);plt.close(fig)
 fig,axes=plt.subplots(2,2,figsize=(9,7))
 for col,((name,p),r) in enumerate(zip(preds.items(),[old,new])):
  cm=np.array(r['later_validation']['scores']['confusion_equal_coin']);axes[0,col].imshow(cm,cmap='RdPu',vmin=0,vmax=1)
  for i in range(2):
   for j in range(2):axes[0,col].text(j,i,f'{cm[i,j]:.1%}',ha='center',va='center')
  axes[0,col].set(xticks=[0,1],yticks=[0,1],xlabel='Predicted',ylabel='Actual',title=name+' at probability0.50')
  for cls,c in zip((0,1),colors):
   m=d['barrier']==cls;axes[1,col].hist(p[m],bins=np.linspace(0,1,26),weights=w[m]/w[m].sum(),histtype='step',color=c,label=f'Actual {cls}')
  axes[1,col].set(xlabel='Gain probability',ylabel='Within-class mass');axes[1,col].legend()
 fig.tight_layout();fig.savefig(OUT/'decisions.png',dpi=140);plt.close(fig)
if __name__=='__main__':run()
