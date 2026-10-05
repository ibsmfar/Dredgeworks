"""One frozen winner, reused evaluation benchmark; no model selection."""
import fcntl,time
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import lightgbm as lgb
from sklearn.metrics import precision_recall_fscore_support,log_loss,precision_recall_curve
from .tune import OUT,SOURCE,read,write,sha,load
from alpha.barrier_lightgbm.small_trial import weights,scores,decision
PINK='#e83e8c';PURPLE='#8950b5'
def save(fig,name):fig.tight_layout();fig.savefig(OUT/(name+'.png'),dpi=150);plt.close(fig)
def main():
 lock=open(OUT/'report.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 if (OUT/'REPORT_COMPLETE.json').exists():return
 frozen=read(OUT/'FINAL_FROZEN.json');assert sha(OUT/'model.txt')==frozen['model_sha256']
 d,rows=load('evaluation');assert len(rows)==1000;a=d['k']==0;y=d['barrier'];w=weights(d,0);w/=w.sum();ids=d['ids'][a];counts=np.bincount(ids,minlength=1000);assert (counts>0).all()
 model=lgb.Booster(model_file=str(OUT/'model.txt'));p=model.predict(d['x'],num_threads=2);np.savez_compressed(OUT/'evaluation_predictions.npz',p=p)
 old=np.load(SOURCE/'fits/5000/evaluation_predictions.npz')['p'];oldpol=read(SOURCE/'fits/5000/COMPLETE.json')['policy'];pol=frozen['policies']['0.5'];preds={'fixed5000':old,'tuned5000':p};pols={'fixed5000':oldpol,'tuned5000':pol};results={};draws={};boot=np.random.default_rng(20261004).integers(0,1000,(1000,1000))
 for name,q in preds.items():
  r=scores(d,y,q);policy=pols[name];cut=policy['cutoff'] if policy['attainable'] else None
  if cut is not None:r.update(decision(d,y,q,cut))
  else:r['policy_unattainable']=True
  assert abs(log_loss(y[a],q[a],sample_weight=w[a])-r['log_loss'])<1e-10
  if cut is not None:
   pr,rc,f,_=precision_recall_fscore_support(y[a],q[a]>=cut,sample_weight=w[a],zero_division=0)
   for key,value in [('precision',pr),('recall',rc),('f1',f)]:np.testing.assert_allclose(value,r[key],atol=1e-10)
   cm=np.zeros((1000,4));np.add.at(cm,(ids,2*y[a]+(q[a]>=cut)),1/counts[ids]);tn,fp,fn,tp=cm[boot].mean(1).T
   draws[name]=dict(precision=tp/np.maximum(tp+fp,1e-15),recall=tp/np.maximum(tp+fn,1e-15),f1=2*tp/np.maximum(2*tp+fp+fn,1e-15));r['coin_bootstrap95']={k:np.quantile(v,[.025,.975]).tolist() for k,v in draws[name].items()}
  r['frozen_policies']={}
  if name=='tuned5000':
   for floor,pp in frozen['policies'].items():r['frozen_policies'][floor]=decision(d,y,q,pp['cutoff']) if pp['attainable'] else dict(attainable=False)
  results[name]=r
 write(OUT/'results.json',results)
 if len(draws)==2:write(OUT/'paired_differences.json',{k:np.quantile(draws['tuned5000'][k]-draws['fixed5000'][k],[.025,.5,.975]).tolist() for k in draws['fixed5000']})
 fig,axs=plt.subplots(1,3,figsize=(13,4))
 for ax,key in zip(axs,['precision','recall','f1']):
  for label,c in [(0,PURPLE),(1,PINK)]:ax.plot(list(results),[r[key][label] if not r.get('policy_unattainable') else np.nan for r in results.values()],'o-',color=c,label=['Negative','Positive'][label])
  ax.set(title=key,ylim=(0,1));ax.legend()
 save(fig,'per_class_comparison')
 fig,axs=plt.subplots(1,2,figsize=(10,4))
 for ax,(name,r) in zip(axs,results.items()):
  cm=np.array(r['confusion_equal_coin']);cm/=cm.sum(1,keepdims=True);ax.imshow(cm,cmap='RdPu',vmin=0,vmax=1)
  for i in range(2):
   for j in range(2):ax.text(j,i,f'{cm[i,j]:.1%}',ha='center')
  ax.set(title=name+(' (.5 diagnostic; no policy)' if r.get('policy_unattainable') else ''),xlabel='Predicted',ylabel='Actual',xticks=[0,1],yticks=[0,1])
 save(fig,'confusions')
 fig,axs=plt.subplots(1,2,figsize=(11,4))
 for (name,q),c in zip(preds.items(),[PURPLE,PINK]):
  pr,rc,_=precision_recall_curve(y[a],q[a],sample_weight=w[a]);axs[0].plot(rc,pr,label=name,color=c)
  rel=results[name]['reliability'];axs[1].plot([r['predicted'] for r in rel],[r['observed'] for r in rel],'o-',label=name,color=c)
 axs[0].set(xlabel='Recall',ylabel='Precision');axs[1].plot([0,1],[0,1],':',color='gray');axs[1].set(xlabel='Predicted probability',ylabel='Observed success')
 for ax in axs:ax.legend()
 save(fig,'pr_calibration')
 trials=[read(p) for p in sorted((OUT/'trials').glob('trial*/COMPLETE.json'))];fig,axs=plt.subplots(1,2,figsize=(12,4))
 for i,c in enumerate([PURPLE,PINK]):axs[0].plot([r['folds'][i]['policies']['0.5']['recall'] for r in trials],'o',color=c,label=f'Fold{i+1}')
 axs[0].legend();axs[0].set(xlabel='Completed trial',ylabel='Development recall at >=50% precision')
 score=np.array([r['objective'] for r in trials]);axs[1].plot(np.maximum.accumulate(score),color=PINK);axs[1].set(xlabel='Completed trial',ylabel='Best mean fold recall')
 save(fig,'search_progress')
 win=frozen['winner']['trial'];r=read(OUT/'trials'/f'trial{win:03d}'/'COMPLETE.json');fig,axs=plt.subplots(1,2,figsize=(12,4))
 for ax,f in zip(axs,r['folds']):
  for name,c in [('train',PURPLE),('validation',PINK)]:ax.plot(f['history'][name]['active_equal_coin_loss'],color=c,label=name)
  ax.axvline(f['rounds']-1,color='gray',ls=':');ax.legend();ax.set(title=f'Winning fold {f["fold"]}',xlabel='Round',ylabel='Equal-coin loss')
 save(fig,'winner_learning_curves')
 gain=model.feature_importance('gain');names=read(SOURCE/'protocol.json')['features'];order=np.argsort(gain);fig,ax=plt.subplots(figsize=(10,8));ax.barh(np.array(names)[order],gain[order]/gain.sum(),color=PURPLE);ax.set_xlabel('Training gain share (includes quiet rows)');save(fig,'feature_gain');write(OUT/'features.json',[dict(feature=n,gain=float(g),share=float(g/gain.sum())) for n,g in zip(names,gain)])
 lines=['# Zeta tuning results','','Active equal-coin metrics. Reused Aug25–28 benchmark, single frozen winner; no new test claim.','', '| Model | Precision | Recall | F1 | Probability loss |','|---|---:|---:|---:|---:|']
 for name,r in results.items():lines.append(f'| {name} | {r["precision"][1]:.2%} | {r["recall"][1]:.2%} | {r["f1"][1]:.4f} | {r["log_loss"]:.4f} |' if not r.get('policy_unattainable') else f'| {name} | No qualifying cutoff | — | — | {r["log_loss"]:.4f} |')
 lines+=['','Final cutoff selected on Aug23 only. Fixed baseline cutoff originally used Aug22–23; comparison includes tuning and cutoff-procedure changes. Same target/features/weighting; reserved days unopened. Bootstrap intervals condition on selected models and resample coins, not market regimes. Training gain is not incremental feature usefulness.']
 for f in sorted(OUT.glob('*.png')):lines+=['',f'![{f.stem}]({f.name})']
 (OUT/'REPORT.md').write_text('\n'.join(lines));write(OUT/'REPORT_COMPLETE.json',dict(at=time.time(),independent_metrics_verified=True,visual_inspection_pending=True))
if __name__=='__main__':main()
