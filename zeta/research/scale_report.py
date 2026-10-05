"""Frozen-evaluation metrics and charts for Zeta scaling. No model selection."""
import json,time
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from sklearn.metrics import precision_recall_curve,roc_curve,confusion_matrix,log_loss
import lightgbm as lgb
from .scale import OUT,read,write,load,sha,status
from alpha.barrier_lightgbm.small_trial import weights,scores,decision
PINK='#e83e8c';PURPLE='#8950b5';COLORS=['#d58bb8',PURPLE,PINK]

def save(fig,name):
 fig.tight_layout();fig.savefig(OUT/f'{name}.png',dpi=150,bbox_inches='tight');plt.close(fig)
def subset(d,m):return {k:v[m] for k,v in d.items() if k!='x'}
def summaries(d,y,p,cut):
 r=scores(d,y,p)
 # Override score helper's default .5 decisions with this model's frozen policy.
 if cut is not None:r.update(decision(d,y,p,cut))
 else:r['policy_unattainable']=True
 return r

def main():
 assert (OUT/'frozen_selection.json').exists()
 status('reporting',step='loading_evaluation');d,rows=load('evaluation');assert len(rows)==1000
 a=d['k']==0;y=d['barrier'];w=weights(d,0);w/=w.sum();proto=read(OUT/'protocol.json');sizes=proto['sizes'];results={};preds={};cuts={}
 days=np.array([r['day'] for r in rows]);rng=np.random.default_rng(902);boot=rng.integers(0,len(rows),(1000,len(rows)))
 for n in sizes:
  folder=OUT/'fits'/str(n);fit=read(folder/'COMPLETE.json');assert sha(folder/'model.txt')==fit['model_sha256']
  model=lgb.Booster(model_file=str(folder/'model.txt'));p=model.predict(d['x'],num_threads=2);preds[n]=p
  pol=fit['policy'];cut=pol['cutoff'] if pol['attainable'] else None;cuts[n]=cut
  r=summaries(d,y,p,cut);freq=fit['training_frequency'];base=float(w@(-y*np.log(freq)-(1-y)*np.log1p(-freq)));r['baseline_loss']=base;r['loss_reduction_percent']=100*(1-r['log_loss']/base)
  r['slices']={}
  for tag,m in [(day,days[d['ids']]==day) for day in sorted(set(days))]+[('under2m',d['age']<120),('2to10m',(d['age']>=120)&(d['age']<600)),('over10m',d['age']>=600)]:
   if (m&a).any():r['slices'][tag]=summaries(subset(d,m),y[m],p[m],cut)
  q=np.clip(p,1e-15,1-1e-15);loss=-y*np.log(q)-(1-y)*np.log1p(-q);cms=[];cl=[];bl=[]
  for i in range(len(rows)):
   m=a&(d['ids']==i);ww=np.ones(m.sum())/m.sum();cl.append(float(ww@loss[m]));bl.append(float(ww@(-y[m]*np.log(freq)-(1-y[m])*np.log1p(-freq))))
   cms.append(np.bincount(2*y[m]+(p[m]>=(cut if cut is not None else .5)),weights=ww,minlength=4))
  cm=np.array(cms);agg=cm[boot].mean(1);tn,fp,fn,tp=agg.T
  r['coin_bootstrap95']={k:np.quantile(v,[.025,.975]).tolist() for k,v in dict(precision=tp/np.maximum(tp+fp,1e-15),recall=tp/np.maximum(tp+fn,1e-15),f1=2*tp/np.maximum(2*tp+fp+fn,1e-15),loss=np.array(cl)[boot].mean(1),loss_reduction_percent=100*(1-np.array(cl)[boot].mean(1)/np.array(bl)[boot].mean(1))).items()}
  r['coin_losses']=cl
  # Independent sklearn verification at the same policy and weighting.
  assert abs(log_loss(y[a],p[a],sample_weight=w[a],labels=[0,1])-r['log_loss'])<1e-10
  if cut is not None:np.testing.assert_allclose(confusion_matrix(y[a],p[a]>=cut,sample_weight=w[a]),r['confusion_equal_coin'],atol=1e-10)
  np.savez_compressed(folder/'evaluation_predictions.npz',p=p);results[str(n)]=r;status('reporting',step='scored',coins=n)
 write(OUT/'results.json',results)
 fig,axs=plt.subplots(1,3,figsize=(14,4))
 for aa,key in zip(axs,['precision','recall','f1']):
  for label,c in [(0,PURPLE),(1,PINK)]:aa.plot(sizes,[results[str(n)][key][label] if cuts[n] is not None else np.nan for n in sizes],'o-',color=c,label=['Negative','Positive'][label])
  aa.set(title=key,xscale='log',ylim=(0,1),xlabel='Training coins');aa.legend()
 save(fig,'per_class_metrics')
 fig,axs=plt.subplots(1,3,figsize=(14,4))
 for aa,n in zip(axs,sizes):
  for label,c in [(0,PURPLE),(1,PINK)]:
   m=a&(y==label);aa.hist(preds[n][m],bins=np.linspace(0,1,31),weights=w[m]/w[m].sum(),color=c,alpha=.5,label=['Failure','Success'][label])
  aa.set(title=f'{n} coins',xlabel='Predicted probability',ylabel='Within-class equal-coin mass');aa.legend()
 save(fig,'all_probability_distributions')
 fig,ax=plt.subplots(1,3,figsize=(14,4))
 for j,(key,title) in enumerate([('precision','Positive precision'),('recall','Positive recall'),('f1','Positive F1')]):
  val=[results[str(n)][key][1] if cuts[n] is not None else np.nan for n in sizes];lo=[results[str(n)]['coin_bootstrap95'][key][0] for n in sizes];hi=[results[str(n)]['coin_bootstrap95'][key][1] for n in sizes]
  ax[j].plot(sizes,val,'o-',color=PINK);ax[j].fill_between(sizes,lo,hi,color=PINK,alpha=.15);ax[j].set(xscale='log',title=title,xlabel='Training coins',ylim=(0,1))
 save(fig,'size_precision_recall_f1')
 fig,ax=plt.subplots(1,3,figsize=(14,4))
 for split,c in [('train',PURPLE),('selection',PINK)]:ax[0].plot(sizes,[read(OUT/f'fits/{n}/COMPLETE.json')[split]['log_loss'] for n in sizes],'o-',label=split,color=c)
 ax[0].plot(sizes,[results[str(n)]['log_loss'] for n in sizes],'o--',label='evaluation',color='#54205b');ax[0].legend();ax[0].set(title='Equal-coin probability loss',xscale='log')
 ax[1].plot(sizes,[results[str(n)]['loss_reduction_percent'] for n in sizes],'o-',color=PINK);ax[1].set(title='Loss reduction vs train-frequency baseline (%)',xscale='log')
 ax[2].plot(sizes,[np.nan if (OUT/f'fits/{n}/recovered_postfit.json').exists() else read(OUT/f'fits/{n}/COMPLETE.json')['seconds']/60 for n in sizes],'o-',color=PURPLE);ax[2].set(title='Fit + scoring minutes (200 recovery omitted)',xscale='log')
 for aa in ax:aa.set_xlabel('Training coins')
 save(fig,'size_loss_runtime')
 fig,ax=plt.subplots(1,3,figsize=(14,4))
 for aa,n in zip(ax,sizes):
  h=read(OUT/f'fits/{n}/history.json')
  for split,c in [('train',PURPLE),('selection',PINK)]:aa.plot(h[split]['equal_coin_active_loss'],label=split,color=c)
  aa.set(title=f'{n} coins — fixed274 rounds',xlabel='Boosting iteration',ylabel='Equal-coin loss');aa.legend()
 save(fig,'boosting_learning_curves')
 fig,ax=plt.subplots(1,2,figsize=(11,4))
 for n,c in zip(sizes,COLORS):
  pp,rr,_=precision_recall_curve(y[a],preds[n][a],sample_weight=w[a]);ax[0].plot(rr,pp,color=c,label=str(n))
  fpr,tpr,_=roc_curve(y[a],preds[n][a],sample_weight=w[a]);ax[1].plot(fpr,tpr,color=c,label=str(n))
 ax[0].axhline(float(w@y),ls=':',color='gray');ax[0].set(xlabel='Recall',ylabel='Precision',title='Equal-coin PR');ax[1].set(xlabel='False positive rate',ylabel='True positive rate',title='Equal-coin ROC')
 for aa in ax:aa.legend(title='Training coins')
 save(fig,'pr_roc')
 fig,ax=plt.subplots(1,3,figsize=(13,4))
 for aa,n in zip(ax,sizes):
  cm=np.array(results[str(n)]['confusion_equal_coin']);cm=cm/cm.sum(1,keepdims=True);aa.imshow(cm,cmap='RdPu',vmin=0,vmax=1)
  for i in range(2):
   for j in range(2):aa.text(j,i,f'{cm[i,j]:.1%}',ha='center',va='center')
  aa.set(title=f'{n} coins'+(' (no qualifying policy; .5 diagnostic)' if cuts[n] is None else ''),xticks=[0,1],yticks=[0,1],xticklabels=['No','Yes'],yticklabels=['Failure','Success'],xlabel='Predicted',ylabel='Actual')
 save(fig,'confusion_matrices')
 fig,ax=plt.subplots(1,2,figsize=(11,4))
 for n,c in zip(sizes,COLORS):
  rel=results[str(n)]['reliability'];ax[0].plot([r['predicted'] for r in rel],[r['observed'] for r in rel],'o-',color=c,label=str(n))
 ax[0].plot([0,1],[0,1],'--',color='gray');ax[0].set(title='Equal-coin calibration',xlabel='Predicted probability',ylabel='Observed success frequency');ax[0].legend()
 for label,c in [(0,PURPLE),(1,PINK)]:
  m=a&(y==label);ax[1].hist(preds[5000][m],bins=np.linspace(0,1,31),weights=w[m]/w[m].sum(),alpha=.55,color=c,label=['Failure','Success'][label])
 ax[1].legend();ax[1].set(title='5000-coin score distribution',xlabel='Probability',ylabel='Within-class weighted mass')
 save(fig,'calibration_probabilities')
 fig,ax=plt.subplots(1,2,figsize=(12,4))
 for aa,keys in zip(ax,[sorted(set(days)),['under2m','2to10m','over10m']]):
  for n,c in zip(sizes,COLORS):aa.plot(keys,[results[str(n)]['slices'][k]['log_loss'] for k in keys],'o-',color=c,label=str(n))
  aa.tick_params(axis='x',rotation=15);aa.set(ylabel='Equal-coin loss');aa.legend()
 ax[0].set_title('Evaluation day');ax[1].set_title('Coin age')
 save(fig,'day_age_loss')
 fs=[read(OUT/f'fits/{n}/features.json') for n in sizes];order=np.argsort([-f['gain_share'] for f in fs[-1]])
 fig,ax=plt.subplots(1,3,figsize=(17,9))
 for aa,key,title in zip(ax,['gain_share','splits','gain_per_split'],['Share of training gain','Split count','Average gain per split']):
  for n,f,c in zip(sizes,fs,COLORS):aa.plot([f[i][key] for i in order],range(24),'o-',color=c,label=str(n))
  aa.set_yticks(range(24),[fs[-1][i]['feature'] for i in order],fontsize=7);aa.invert_yaxis();aa.set_title(title);aa.legend()
 save(fig,'feature_importance')
 # Deterministic <=100 rows per coin for diagnostic distributions; weights restore equal coin mass.
 picks=[];ww=[]
 for i in range(len(rows)):
  ix=np.flatnonzero(a&(d['ids']==i));take=ix[np.linspace(0,len(ix)-1,min(100,len(ix)),dtype=int)];picks.extend(take);ww.extend([1/len(take)/len(rows)]*len(take))
 picks=np.array(picks);ww=np.array(ww);x=d['x'][picks];yy=y[picks];names=proto['features']
 fig,axs=plt.subplots(6,4,figsize=(16,19));diag={}
 # Bin cutpoints come from training200, never outcome-selected on evaluation.
 tr,_=load('train',200)
 for j,aa in enumerate(axs.flat):
  finite=np.isfinite(x[:,j]);vals=x[finite,j];low,high=np.quantile(vals,[.01,.99]);aa.hist(np.clip(vals,low,high),bins=25,weights=ww[finite],color=PURPLE);aa.set_title(names[j],fontsize=8)
  tv=tr['x'][:,j];tv=tv[np.isfinite(tv)];edges=np.unique(np.quantile(tv,np.linspace(0,1,9)))
  bins=np.searchsorted(edges[1:-1],x[:,j]);records=[]
  for b in range(max(1,len(edges)-1)):
   m=finite&(bins==b);records.append(dict(bin=b,mass=float(ww[m].sum()),success=float(ww[m]@yy[m]/ww[m].sum()) if m.any() else None))
  diag[names[j]]=dict(missing_equal_coin=float(ww[~finite].sum()),train_bin_edges=edges.tolist(),outcomes=records)
 save(fig,'feature_distributions');write(OUT/'feature_diagnostics.json',diag)
 fig,aa=plt.subplots(figsize=(10,7));aa.barh(names,[diag[name]['missing_equal_coin'] for name in names],color=PURPLE);aa.tick_params(axis='y',labelsize=7);aa.set(xlabel='Equal-coin missing fraction',title='Feature missingness on sampled active evaluation rows');save(fig,'feature_missingness')
 fig,axs=plt.subplots(6,4,figsize=(16,19))
 for j,aa in enumerate(axs.flat):
  rec=diag[names[j]]['outcomes'];aa.plot([v['bin'] for v in rec],[np.nan if v['success'] is None else v['success'] for v in rec],'o-',color=PINK);aa.set(title=names[j],ylim=(0,1));aa.title.set_fontsize(8)
 save(fig,'feature_outcome_bins')
 corr=np.zeros((24,24))
 for i in range(24):
  for j in range(24):
   m=np.isfinite(x[:,i])&np.isfinite(x[:,j]);v=ww[m];v=v/v.sum();xi=x[m,i];xj=x[m,j];ci=xi-v@xi;cj=xj-v@xj;den=np.sqrt((v@(ci*ci))*(v@(cj*cj)));corr[i,j]=(v@(ci*cj))/den if den>0 else 0
 fig,aa=plt.subplots(figsize=(12,10));im=aa.imshow(corr,cmap=LinearSegmentedColormap.from_list('pink_purple',['#e83e8c','#faf7fa','#8950b5']),vmin=-1,vmax=1);aa.set_xticks(range(24),names,rotation=90,fontsize=7);aa.set_yticks(range(24),names,fontsize=7);fig.colorbar(im,ax=aa);save(fig,'feature_correlations')
 write(OUT/'feature_correlations.json',dict(features=names,correlation=corr.tolist(),note='Equal-coin deterministic active-row sample, pairwise finite; zero denotes undefined variance if feature constant'))
 lines=['# Zeta scaling results','','All headline metrics: active origins, equal-coin weighting. Fixed24 features and274 rounds; no hyperparameter search.','', '| Training coins | Precision | Recall | F1 | Log loss | Baseline loss reduction |', '|---|---:|---:|---:|---:|---:|']
 for n in sizes:
  r=results[str(n)];lines.append(f"| {n} | {r['precision'][1]:.2%} | {r['recall'][1]:.2%} | {r['f1'][1]:.3f} | {r['log_loss']:.4f} | {r['loss_reduction_percent']:.2f}% |" if cuts[n] is not None else f'| {n} | No qualifying selection policy | — | — | {r["log_loss"]:.4f} | {r["loss_reduction_percent"]:.2f}% |')
 lines+=['','Intervals resample whole coins conditional on fixed models; four evaluation days do not establish regime-wide stability. Gain includes quiet training rows. Feature bins/correlations are descriptive, not evidence of causal or incremental usefulness. Evaluation excludes previous400 validation coins; no global historical-pristineness claim. No executable profit claim.','']
 if (OUT/'authorized_shard_exclusion.json').exists():
  lines+=['Evaluation coverage exception: user authorized excluding candidates dependent on unreadable archive shards. Replacements follow the original same-day ordering and eligibility, retaining 250 coins per day. This evaluation does not represent inaccessible populations. See exclusions.json and authorized_shard_exclusion.json for affected candidates and reasons.','']
 for path in sorted(OUT.glob('*.png')):lines += [f'![{path.stem}]({path.name})','']
 (OUT/'REPORT.md').write_text('\n'.join(lines));write(OUT/'METRICS_VERIFIED.json',dict(at=time.time(),sklearn_logloss_confusion_verified=True,pending='Visual inspection required'))
 write(OUT/'REPORT_COMPLETE.json',dict(at=time.time(),plots=len(list(OUT.glob('*.png')))));status('report_complete',plots=len(list(OUT.glob('*.png'))))
if __name__=='__main__':main()
