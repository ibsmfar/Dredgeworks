"""One fixed time-context fit on precisely Gamma's training rows and weights."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='2'
import json,time,fcntl
from pathlib import Path
import numpy as np
import lightgbm as lgb
from sklearn.metrics import log_loss,precision_recall_fscore_support,confusion_matrix,precision_recall_curve
from alpha.barrier_lightgbm.small_trial import sha,write,weights,scores,thresholds,decision
ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/'alpha/generated/gamma_10k_3bars_20261003_v1'
HISTORY=ROOT/'alpha/generated/barrier_history_20261002_v1'
OUT=ROOT/'alpha/generated/gamma_10k_time_control_20261003_v1'

def run():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  assert not (OUT/'model.txt').exists(),'Refusing duplicate fit'
  source=json.loads((SOURCE/'protocol.json').read_text());hashes=json.loads((SOURCE/'data_checksums.json').read_text())
  data={}
  for s,h in hashes.items():
   assert sha(SOURCE/f'{s}.npz')==h
   data[s]=dict(np.load(SOURCE/f'{s}.npz'))
  names=json.loads((HISTORY/'feature_names.json').read_text())['transaction'];assert len(names)==24
  protocol=dict(source_protocol_sha256=sha(SOURCE/'protocol.json'),source_data_sha256=hashes,
                rows_labels_weights='Exact same Gamma NPZ rows, ids, barrier labels and equal-coin weights; only x replaced by control.',
                features=names,parameters=source['parameters'],rounds=274,new_fits=1,
                comparison='Frozen original transaction model; new time-context model trained on Gamma rows; frozen Gamma.',
                thresholds='Same earlier threshold split and 20-coin/two-day support; no later selection',
                limitations='Single seed; feature_fraction=.8 selects different features with different schemas. Original-model contrast also changes quiet weighting and training origins; not a pure training-size experiment.',
                reserved_labels_loaded=False,code_sha256=sha(Path(__file__)))
  write(OUT/'protocol.json',protocol)
  train=data['train'];val=data['round_selection'];w=weights(train);w*=len(w)/w.sum();wv=weights(val);wv*=len(wv)/wv.sum()
  ds=lgb.Dataset(train['control'],label=train['barrier'],weight=w,feature_name=names)
  vs=lgb.Dataset(val['control'],label=val['barrier'],weight=wv,reference=ds)
  write(OUT/'status.json',dict(stage='fitting',pid=os.getpid(),time=time.time()))
  history={};model=lgb.train(dict(source['parameters'],metric='binary_logloss'),ds,num_boost_round=274,valid_sets=[ds,vs],valid_names=['train','round_selection'],callbacks=[lgb.record_evaluation(history),lgb.log_evaluation(50)])
  model.save_model(str(OUT/'model.txt'));write(OUT/'boosting_curve.json',history)
  sel=data['threshold_selection'];policy=thresholds(sel,model.predict(sel['control']),source['splits']['threshold_selection'],'barrier')
  write(OUT/'frozen_policy.json',dict(time=time.time(),later_scored=False,policy=policy))
  old=json.loads((SOURCE/'results.json').read_text());results={'gamma':old['gamma'],'original':old['previous'],'time_control':{}};verification=[]
  for s,d in data.items():
   p=model.predict(d['control']);np.savez_compressed(OUT/f'{s}_predictions.npz',p=p)
   r=dict(scores=scores(d,d['barrier'],p),policies={f:decision(d,d['barrier'],p,v['cutoff']) for f,v in policy.items() if v['attainable']})
   ww=weights(d);np.testing.assert_allclose(log_loss(d['barrier'],p,sample_weight=ww),r['scores']['log_loss'],atol=1e-10)
   for v in [r['scores'],*r['policies'].values()]:
    pred=p>=v['cutoff'];pr,re,f,_=precision_recall_fscore_support(d['barrier'],pred,labels=[0,1],sample_weight=ww,zero_division=0)
    np.testing.assert_allclose([pr,re,f],[v['precision'],v['recall'],v['f1']],atol=1e-10)
    np.testing.assert_allclose(confusion_matrix(d['barrier'],pred,labels=[0,1],sample_weight=ww/ww.sum()),v['confusion_equal_coin'],atol=1e-10)
   results['time_control'][s]=r;verification.append(dict(split=s,passed=True))
  write(OUT/'results.json',results);write(OUT/'independent_checks.json',verification)
  counts={}
  for s,d in data.items():
   rows=source['splits'][s];n=np.bincount(d['ids'],minlength=len(rows));pos=np.bincount(d['ids'],weights=d['barrier'],minlength=len(rows)).astype(int)
   counts[s]=dict(coins=[dict(mint=row['mint'],day=row['day'],rows=int(n[i]),positives=int(pos[i])) for i,row in enumerate(rows)],
                  represented=int((n>0).sum()),under5_rows=int(((n>0)&(n<5)).sum()),no_positive_represented=int(((n>0)&(pos==0)).sum()),
                  rows_per_represented_coin_quantiles=np.quantile(n[n>0],[0,.25,.5,.75,1]).tolist())
  write(OUT/'coin_support.json',counts)
  d=data['later_validation'];preds={'time_control':np.load(OUT/'later_validation_predictions.npz')['p'],
                                  'gamma':np.load(SOURCE/'gamma_later_validation_predictions.npz')['p'],
                                  'original':np.load(SOURCE/'previous_later_validation_predictions.npz')['p']}
  ids=np.unique(d['ids']);loss={}
  for name,p in preds.items():
   p=np.clip(p,1e-15,1-1e-15);l=-d['barrier']*np.log(p)-(1-d['barrier'])*np.log1p(-p)
   loss[name]=np.array([l[d['ids']==i].mean() for i in ids])
  rng=np.random.default_rng(812);sample=rng.integers(0,len(ids),(2000,len(ids)));ci={}
  for name in ('gamma','original'):
   diff=loss['time_control']-loss[name];ci['time_control_minus_'+name]=dict(mean=float(diff.mean()),interval95=np.quantile(diff[sample].mean(1),[.025,.975]).tolist())
  write(OUT/'paired_loss_uncertainty.json',dict(comparisons=ci,note='2000 paired coin bootstrap draws; conditional on frozen models, not day/training/selection uncertainty.'))
  plot(data,results,preds,history)
  lines=['# Time-context control at $10,000 bar closes','',
         'One new fit. Exactly the same 2,932 training rows, labels, coin weights and 274 rounds as Gamma. Twenty-four transaction-corrected time-context inputs replace twenty bar-context inputs. No tuning or CUSUM.',
         '', '| Model | Train-cohort loss | Later loss | Later AP | Gain precision | Gain recall | Gain F1 |',
         '|---|---:|---:|---:|---:|---:|---:|']
  for name in ('original','time_control','gamma'):
   r=results[name]['later_validation']['scores'];lines.append(f"| {name} | {results[name]['train']['scores']['log_loss']:.4f} | {r['log_loss']:.4f} | {r['average_precision']:.4f} | {r['precision'][1]:.1%} | {r['recall'][1]:.1%} | {r['f1'][1]:.4f} |")
  lines+=['','Precision/recall/F1 above all use the same fixed probability cutoff 0.50, not a selected 50%-precision policy. Equal-coin metrics on identical 773 later rows / 32 coins. All threshold policies are separately recorded; no unsupported later cutoff selected.',
          '', '## Training support','',json.dumps({k:v for k,v in counts['train'].items() if k!='coins'},indent=2),
          '', '## Paired later loss differences (negative favors new time control)','',json.dumps(ci,indent=2),
          '', 'The original model used more/different training origins and quiet-row weighting. Its comparison cannot isolate data quantity alone. The new control versus Gamma holds rows, labels, weights and parameters fixed; feature schema and feature-subsampling realization differ. Single seed, exposed development data, overlapping labels, and execution-price proxies limit inference. No fresh test or profitability claim.',
          '', 'No row sampling, feature selection or tree tuning was performed. Per-coin rows and positives are in coin_support.json. Full per-class metrics, confusion matrices and probability diagnostics are in results.json. Independent sklearn checks passed.',
          '', '![Comparison](comparison.png)','', '![Confusions](confusions.png)','', '![Probability distributions](probabilities.png)']
  (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')
  write(OUT/'COMPLETE.json',dict(time=time.time(),new_fits=1,model_sha256=sha(OUT/'model.txt'),reserved_labels_loaded=False));print('\n'.join(lines[:12]))

def plot(data,results,preds,history):
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 colors={'original':'#6542a6','time_control':'#df5ca9','gamma':'#a987c5'}
 fig,axes=plt.subplots(1,2,figsize=(11,4));d=data['later_validation'];w=weights(d)
 for name,p in preds.items():
  pr,re,_=precision_recall_curve(d['barrier'],p,sample_weight=w);axes[0].plot(re,pr,label=name,color=colors[name])
 for name,c in [('train','#6542a6'),('round_selection','#df5ca9')]:axes[1].plot(np.arange(1,275),history[name]['binary_logloss'],label=name,color=c)
 axes[0].set(xlabel='Gain recall',ylabel='Gain precision',title='Same later prediction moments');axes[0].legend()
 axes[1].set(xlabel='Round (274 fixed)',ylabel='Probability loss',title='New time-context control');axes[1].legend();fig.tight_layout();fig.savefig(OUT/'comparison.png',dpi=140);plt.close(fig)
 fig,axes=plt.subplots(1,3,figsize=(11,3.5))
 for ax,name in zip(axes,('original','time_control','gamma')):
  cm=np.array(results[name]['later_validation']['scores']['confusion_equal_coin']);ax.imshow(cm,cmap='RdPu',vmin=0,vmax=1)
  for i in range(2):
   for j in range(2):ax.text(j,i,f'{cm[i,j]:.1%}',ha='center',va='center')
  ax.set(xticks=[0,1],yticks=[0,1],xlabel='Predicted',ylabel='Actual',title=name+' (cutoff 0.50)')
 fig.tight_layout();fig.savefig(OUT/'confusions.png',dpi=140);plt.close(fig)
 fig,axes=plt.subplots(1,3,figsize=(11,3.5))
 for ax,name in zip(axes,('original','time_control','gamma')):
  for cls,c in [(0,'#6542a6'),(1,'#df5ca9')]:
   m=d['barrier']==cls;ax.hist(preds[name][m],bins=np.linspace(0,1,21),weights=w[m]/w[m].sum(),histtype='step',label=f'Actual {cls}',color=c)
  ax.set(xlabel='Gain probability',ylabel='Within-class mass',title=name);ax.legend()
 fig.tight_layout();fig.savefig(OUT/'probabilities.png',dpi=140);plt.close(fig)
if __name__=='__main__':run()
