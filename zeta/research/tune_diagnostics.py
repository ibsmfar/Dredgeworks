"""Frozen artifact diagnostics; descriptive benchmark only, no selection."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import json,fcntl,time
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import lightgbm as lgb
from sklearn.metrics import log_loss,average_precision_score,brier_score_loss,precision_recall_fscore_support
from .tune import OUT,SOURCE,read,write,load,data,sha
from alpha.barrier_lightgbm.small_trial import weights
PINK='#e83e8c';PURPLE='#8950b5';INDEX={}
def save(fig,name,question):
 fig.tight_layout();fig.savefig(OUT/(name+'.png'),dpi=150);plt.close(fig);INDEX[name]=question

def main():
 lock=open(OUT/'diagnostics.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 frozen=read(OUT/'FINAL_FROZEN.json');assert sha(OUT/'model.txt')==frozen['model_sha256'];r=read(OUT/'results.json');d,rows=load('evaluation');a=d['k']==0;y=d['barrier'][a];ids=d['ids'][a];age=d['age'][a];outcome=d['outcome'][a];w=weights(d,0)[a];w/=w.sum();p=np.load(OUT/'evaluation_predictions.npz')['p'][a];old=np.load(SOURCE/'fits/5000/evaluation_predictions.npz')['p'][a];names=['fixed5000','tuned5000'];preds=[old,p];cols=[PURPLE,PINK];days=np.array([x['day'] for x in rows])[ids];freq=read(SOURCE/'fits/5000/COMPLETE.json')['training_frequency'];baseline_loss=log_loss(y,np.full(len(y),freq),sample_weight=w);extra={}
 for name,q in zip(names,preds):
  pp,rr,ff,_=precision_recall_fscore_support(y,q>=r[name]['cutoff'],sample_weight=w,zero_division=0)
  for k,v in [('precision',pp),('recall',rr),('f1',ff)]:np.testing.assert_allclose(v,r[name][k],atol=1e-10)
  ll=log_loss(y,q,sample_weight=w);ap=average_precision_score(y,q,sample_weight=w);brier=brier_score_loss(y,q,sample_weight=w)
  assert abs(ll-r[name]['log_loss'])<1e-10 and abs(ap-r[name]['average_precision'])<1e-10 and abs(brier-r[name]['brier'])<1e-10
  extra[name]=dict(probability_loss=ll,train_frequency_loss=baseline_loss,loss_reduction=1-ll/baseline_loss,average_precision=ap,brier=brier,accuracy=r[name]['accuracy'],balanced_accuracy=r[name]['balanced_accuracy'],macro_f1=r[name]['macro_f1'])
 print('Independent metrics verified',flush=True)
 fig,axs=plt.subplots(1,2,figsize=(10,4))
 for ax,name in zip(axs,names):
  cm=np.array(r[name]['confusion_equal_coin']);cm/=cm.sum();ax.imshow(cm,cmap='RdPu',vmin=0,vmax=1)
  for i in range(2):
   for j in range(2):ax.text(j,i,f'{cm[i,j]:.2%}',ha='center')
  ax.set(title=name,xlabel='Predicted',ylabel='Actual',xticks=[0,1],yticks=[0,1])
 save(fig,'confusion_mass','What fraction of equal-coin mass lies in each confusion cell?')
 fig,axs=plt.subplots(1,2,figsize=(11,4))
 for ax,name,q in zip(axs,names,preds):
  for label,color in zip((0,1),cols):
   m=y==label;ax.hist(q[m],bins=np.linspace(0,1,31),weights=w[m]/w[m].sum(),histtype='step',color=color,label=f'Actual {label}')
  ax.axvline(r[name]['cutoff'],color='gray',ls=':');ax.legend();ax.set(title=name,xlabel='Predicted gain probability',ylabel='Conditional equal-coin mass')
 save(fig,'probability_distributions','How separated are predicted probabilities for actual gains and failures?')
 fig,axs=plt.subplots(1,2,figsize=(11,4))
 for ax,name,q in zip(axs,names,preds):
  order=np.argsort(-q);qq=q[order];ww=w[order];yy=y[order];mass=np.cumsum(ww);tp=np.cumsum(ww*yy);ix=np.unique(np.r_[np.linspace(0,len(q)-1,1200,dtype=int),len(q)-1]);pr=tp[ix]/mass[ix];rc=tp[ix]/(w@y);f=2*pr*rc/np.maximum(pr+rc,1e-15)
  for val,color,label in [(pr,PURPLE,'Precision'),(rc,PINK,'Recall'),(f,'#bd8fce','F1')]:ax.plot(qq[ix],val,color=color,label=label)
  ax.axvline(r[name]['cutoff'],color='gray',ls=':');ax.legend();ax.set(title=name+' (descriptive)',xlabel='Cutoff',ylabel='Score',ylim=(0,1))
 save(fig,'cutoff_profiles','What is the descriptive trade-off around the frozen cutoff? No reselection.')
 def slice_scores(mask,q,cut):
  yy=y[mask];ww=w[mask];call=q[mask]>=cut;tp=float(ww[call&(yy==1)].sum());fp=float(ww[call&(yy==0)].sum());fn=float(ww[~call&(yy==1)].sum());den=ww.sum()
  return dict(precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None,f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,coins=int(len(np.unique(ids[mask]))),call_mass=float(ww[call].sum()/den),tp=tp,fp=fp,fn=fn)
 slices={};edges=[0,60,120,300,600,1800,3600,np.inf];age_labels=['0–1m','1–2m','2–5m','5–10m','10–30m','30–60m','60m+']
 for typ,labels,masks in [('day',sorted(set(days)),[days==day for day in sorted(set(days))]),('age',age_labels,[(age>=lo)&(age<hi) for lo,hi in zip(edges[:-1],edges[1:])])]:
  slices[typ]={};fig,axs=plt.subplots(1,3,figsize=(13,4))
  for name,q,color in zip(names,preds,cols):
   scores=[slice_scores(m,q,r[name]['cutoff']) for m in masks];slices[typ][name]=dict(zip(labels,scores))
   for ax,key in zip(axs,['precision','recall','f1']):ax.plot(labels,[s[key] for s in scores],'o-',label=name,color=color);ax.set(title=key,ylim=(0,1));ax.tick_params(axis='x',rotation=35)
  axs[0].legend();save(fig,typ+'_slices','How do equal-coin performance and coverage vary by '+typ+'? Original weights retained within slices.')
 errors={};fig,axs=plt.subplots(1,2,figsize=(11,4))
 for ax,name,q in zip(axs,names,preds):
  call=q>=r[name]['cutoff'];groups=[call&(y==1),call&(outcome==-1),call&(outcome==0),~call&(y==1)];labels=['True gain calls','False: downside','False: timeout','Missed gains'];values=[float(w[m].sum()) for m in groups];errors[name]=dict(zip(labels,values));ax.bar(labels,values,color=[PURPLE,PINK,'#cd91cb','#ad6ec5']);ax.set(title=name,ylabel='Equal-coin population mass');ax.tick_params(axis='x',rotation=30)
 save(fig,'error_profiles','Do incorrect calls reflect downside or timeout, and how many gains are missed?')
 percoin={};fig,axs=plt.subplots(1,2,figsize=(11,4))
 for name,q,color in zip(names,preds,cols):
  count=np.bincount(ids);call=q>=r[name]['cutoff'];tp=np.bincount(ids,weights=call*y);fp=np.bincount(ids,weights=call*(1-y));fn=np.bincount(ids,weights=(~call)*y);f=2*tp/np.maximum(2*tp+fp+fn,1e-15);ql=np.clip(q,1e-15,1-1e-15);loss=np.bincount(ids,weights=-y*np.log(ql)-(1-y)*np.log1p(-ql))/count;percoin[name]=dict(f1=f.tolist(),loss=loss.tolist());axs[0].hist(f,bins=25,histtype='step',color=color,label=name);axs[1].hist(loss,bins=25,histtype='step',color=color,label=name)
 for ax,title in zip(axs,['Per-coin gain F1 (undefined set to zero)','Per-coin probability loss']):ax.set(title=title,ylabel='Coins');ax.legend()
 save(fig,'per_coin_variability','How broadly are performance gains distributed across coins?')
 paired=read(OUT/'paired_differences.json');fig,ax=plt.subplots(figsize=(7,4));keys=['precision','recall','f1'];mid=np.array([paired[k][1] for k in keys]);lo=np.array([paired[k][0] for k in keys]);hi=np.array([paired[k][2] for k in keys]);ax.errorbar(keys,mid,yerr=[mid-lo,hi-mid],fmt='o',color=PINK,capsize=5);ax.axhline(0,color='gray',ls=':');ax.set(ylabel='Tuned minus fixed',title='Paired coin-bootstrap 95% intervals');save(fig,'paired_uncertainty','How uncertain is the observed baseline-to-tuned difference?')
 trials=[read(f) for f in sorted((OUT/'trials').glob('trial*/COMPLETE.json'))];baseline=read(OUT/'trials/baseline_fixed274/COMPLETE.json');win=read(OUT/'trials'/f"trial{frozen['winner']['trial']:03d}"/'COMPLETE.json');confirmation=read(OUT/'trials'/f"confirm{frozen['winner']['trial']:03d}"/'COMPLETE.json')
 def gap(t):return np.mean([f['loss']-f['history']['train']['active_equal_coin_loss'][f['rounds']-1] for f in t['folds']])
 highgap=max(trials,key=gap);hightrain=max(trials,key=lambda t:np.mean([f['history']['train']['active_equal_coin_loss'][f['rounds']-1] for f in t['folds']]))
 examples=[('Fixed274',baseline),('Winner seed7',win),('Winner seed17',confirmation),('Largest fit gap',highgap),('Highest training loss',hightrain)]
 fig,axs=plt.subplots(len(examples),2,figsize=(12,15))
 for aa,(label,t) in zip(axs,examples):
  for ax,f in zip(aa,t['folds']):
   for name,color in [('train',PURPLE),('validation',PINK)]:ax.plot(np.arange(1,len(f['history'][name]['active_equal_coin_loss'])+1),f['history'][name]['active_equal_coin_loss'],color=color,label=name)
   ax.axvline(f['rounds'],ls=':',color='gray');ax.set(title=f"{label}: fold {f['fold']}",xlabel='Round',ylabel='Equal-coin loss');ax.legend()
 save(fig,'learning_diagnostics','Where do train and validation curves diverge or remain high? Descriptive examples, not proof of causes.')
 heat=np.array([[f['policies']['0.5']['recall'] for f in t['folds']] for t in trials]);fig,ax=plt.subplots(figsize=(6,11));im=ax.imshow(heat,aspect='auto',cmap='RdPu');ax.set(xticks=[0,1],xticklabels=['Fold1','Fold2'],yticks=range(len(trials)),yticklabels=[t['tag'] for t in trials],title='Recall at development precision ≥50%');fig.colorbar(im,ax=ax);save(fig,'trial_fold_heatmap','Are promising trials good on both chronological folds?')
 unique={json.dumps(t['parameters'],sort_keys=True):t for t in trials};fig,axs=plt.subplots(2,4,figsize=(14,7))
 for ax,key in zip(axs.flat,win['parameters']):
  ts=list(unique.values());ax.scatter([t['parameters'][key] for t in ts],[t['objective'] for t in ts],color=PURPLE,alpha=.65);ax.set(xlabel=key,ylabel='Mean fold recall')
 fig.suptitle('Exploratory associations: other parameters vary; duplicate settings collapsed');save(fig,'parameter_associations','Which parameter settings correlate with better scores? Not controlled effects.')
 trialaudit=[dict(tag=t['tag'],rounds=[f['rounds'] for f in t['folds']],trained_rounds=[len(f['history']['validation']['active_equal_coin_loss']) for f in t['folds']],at_cap=[len(f['history']['validation']['active_equal_coin_loss'])>=1500 for f in t['folds']],qualified=[f['policies']['0.5']['attainable'] for f in t['folds']],gap=gap(t)) for t in trials]
 fig,axs=plt.subplots(1,2,figsize=(12,4));axs[0].bar(range(len(trials)),[t['seconds']/60 for t in trials],color=PURPLE);axs[0].set(xlabel='Trial',ylabel='Minutes',title='Trial runtime, both folds');axs[1].plot([f['rounds'] for t in trials for f in t['folds']],'o',color=PINK);axs[1].axhline(1500,color='gray',ls=':');axs[1].set(xlabel='Trial-fold',ylabel='Selected rounds',title='Selected rounds and budget cap');save(fig,'runtime_rounds','Which trials are slow or limited by the round cap?')
 models=[lgb.Booster(model_file=str(SOURCE/'fits/5000/model.txt')),lgb.Booster(model_file=str(OUT/'model.txt'))];features=read(SOURCE/'protocol.json')['features'];fi={};fig,axs=plt.subplots(1,2,figsize=(13,8));order=np.argsort(models[1].feature_importance('gain'))
 for ax,model,name,color in zip(axs,models,names,cols):
  gain=model.feature_importance('gain');splits=model.feature_importance('split');fi[name]=[dict(feature=feature,gain=float(g),share=float(g/gain.sum()),splits=int(n),average_gain=float(g/n) if n else None) for feature,g,n in zip(features,gain,splits)];ax.barh(np.array(features)[order],gain[order]/gain.sum(),color=color);ax.set(title=name,xlabel='Training gain share, includes quiet rows')
 save(fig,'feature_gain_comparison','Does tuning change which features the model uses? Gain is not held-out usefulness.')
 tr=data('train2');xx=tr['x'];step=max(1,len(xx)//100000);sample=np.asarray(xx[::step],dtype=float);missing=np.mean(~np.isfinite(sample),axis=0);fill=sample.copy()
 for j in range(fill.shape[1]):
  col=fill[:,j];ok=np.isfinite(col);col[~ok]=np.median(col[ok]) if ok.any() else 0
 with np.errstate(divide='ignore',invalid='ignore'):corr=np.corrcoef(fill,rowvar=False)
 fig,axs=plt.subplots(1,2,figsize=(15,8));im=axs[0].imshow(corr,cmap='PiYG',vmin=-1,vmax=1);axs[0].set(xticks=range(24),yticks=range(24),xticklabels=features,yticklabels=features,title='Training-cache correlation reference');axs[0].tick_params(axis='x',rotation=90,labelsize=6);axs[0].tick_params(axis='y',labelsize=6);fig.colorbar(im,ax=axs[0]);axs[1].barh(features,missing,color=PINK);axs[1].set(xlabel='Missing fraction',title='Systematic training-cache sample');save(fig,'feature_quality_reference','Which inputs overlap or are missing? Sampled cached training rows, not causal importance.')
 scale=read(SOURCE/'results.json');fig,axs=plt.subplots(1,2,figsize=(11,4))
 for ax,key in zip(axs,['f1','log_loss']):
  sizes=[200,1000,5000];values=[scale[str(n)][key][1] if key=='f1' else scale[str(n)][key] for n in sizes];ax.plot(sizes,values,'o-',color=PURPLE);ax.set(xlabel='Training coins',ylabel=key,title='Earlier fixed-274 scaling experiment')
 save(fig,'earlier_data_learning','How did more coins help the earlier fixed model? These are not tuned learning curves.')
 write(OUT/'diagnostics.json',dict(at=time.time(),independent_metrics=extra,slices=slices,error_mass=errors,trial_audit=trialaudit,unique_settings=len(unique),confirmation_distinct_configs=1,features=fi,training_reference=dict(rows=len(sample),missing=missing.tolist(),correlations=np.nan_to_num(corr).tolist()),percoin=percoin))
 write(OUT/'chart_index_extra.json',INDEX);print('Supplemental charts complete',flush=True)
if __name__=='__main__':main()
