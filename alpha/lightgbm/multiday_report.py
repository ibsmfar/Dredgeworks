"""Persist frozen held-out evaluation and pink/purple diagnostics."""
import json,time
from pathlib import Path
import numpy as np
import lightgbm as lgb
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from sklearn.metrics import roc_curve,precision_recall_curve
from alpha.lightgbm.multiday_experiments import OUT,TRIALS,LABELS,FEATURES,load,rows,weight,summary,grouped,write,sha
COLORS=['#6f238b','#9b3fb3','#c866bb','#eb86bd','#f6b1d1'];CMAP=LinearSegmentedColormap.from_list('pinkpurple',['#fff2fa','#efa2d4','#9d46b5','#572172'])
def save(name):
 plt.tight_layout();plt.savefig(OUT/'plots'/f'{name}.png',dpi=150);plt.close()
def heat(cm,title,name):
 fig,ax=plt.subplots(figsize=(8,6));im=ax.imshow(cm,cmap=CMAP);ax.set(xticks=range(5),yticks=range(5),xticklabels=LABELS,yticklabels=LABELS,xlabel='Predicted',ylabel='Actual',title=title);plt.setp(ax.get_xticklabels(),rotation=35,ha='right')
 for a in range(5):
  for b in range(5):ax.text(b,a,f'{cm[a,b]:.2f}' if cm.max()<=1 else str(int(cm[a,b])),ha='center',va='center',color='white' if cm[a,b]>cm.max()*.6 else '#381244')
 fig.colorbar(im,ax=ax);save(name)
def data_audit():
 from collections import deque
 records=[]
 for split in ('train','validation','test'):
  for r in rows(split):
   with np.load(r['path']) as z:
    mask=z['k']==0;t=z['age'][mask];p=z['x'][mask,7].astype(float);y=z['y'][mask];up=deque();down=deque();right=0;ng=nc=eligible=0
    for i in range(len(t)):
     if t[i]>r['end']-r['start']-600:continue
     while right<len(t) and t[right]<=t[i]+300:
      while up and p[up[-1]]<=p[right]:up.pop()
      while down and p[down[-1]]>=p[right]:down.pop()
      up.append(right);down.append(right);right+=1
     while up and up[0]<=i:up.popleft()
     while down and down[0]<=i:down.popleft()
     eligible+=1
     ng+=bool(up and p[up[0]]-p[i]>=np.log(1.2) and y[i]!=4)
     nc+=bool(down and p[down[0]]-p[i]<np.log(.8) and y[i]!=0)
    delta=np.diff(p);buy=z['x'][mask,0][1:]==1
    records.append(dict(split=split,mint=r['mint'],eligible_origins=eligible,intrawindow_gain20_endpoint_not_gain20=ng,intrawindow_crash20_endpoint_not_crash20=nc,mean_execution_log_move_after_buy=float(delta[buy].mean()) if buy.any() else None,mean_execution_log_move_after_sell=float(delta[~buy].mean()) if (~buy).any() else None,preparation=json.loads(Path(r['path']).with_suffix('.json').read_text())))
 write(OUT/'data_audit.json',dict(records=records,note='Execution-price path diagnostic; not fillable midprices. Last ten minutes excluded from this diagnostic because numeric caches omit unscored final five minutes. Other experiments retain all eligible origins. Future path is diagnostic only, never an input.'))

def report():
 (OUT/'plots').mkdir(exist_ok=True);selection=json.loads((OUT/'selection.json').read_text());assert sha(selection['model'])==selection['model_sha256'];test=load(rows('test'));model=lgb.Booster(model_file=selection['model']);p=model.predict(test['x'][:,selection['columns']]);prior=np.array(selection['train_frequency']);baseline=np.tile(prior,(len(p),1));scores=summary(test,p);base=summary(test,baseline)
 np.savez_compressed(OUT/'test_probabilities.npz',p=p.astype(np.float32),y=test['y'],k=test['k'],ids=test['ids'],age=test['age']);write(OUT/'test_metrics.json',dict(model=scores,baseline=base,groups=grouped(test,p),coin_index=test['rows'],evaluated=time.time()))
 results=json.loads((OUT/'results.json').read_text());selected=next(r for r in results if r['name']==selection['trial'])
 for kind in ('active','quiet'):
  if kind not in scores:continue
  s=scores[kind];cm=np.array(s['confusion_equal_coin']);heat(np.array(s['confusion_counts']),f'Reserved {kind}: raw confusion counts',f'{kind}_confusion_counts');heat(cm,f'Reserved {kind}: equal coin confusion mass',f'{kind}_confusion_equal_coin');heat(np.divide(cm,cm.sum(1,keepdims=True),out=np.zeros_like(cm),where=cm.sum(1,keepdims=True)>0),f'Reserved {kind}: recall by actual class',f'{kind}_confusion_recall')
  fig,ax=plt.subplots(figsize=(9,4));xx=np.arange(5);ax.bar(xx-.2,s['actual_share'],.4,color=COLORS[0],label='Actual');ax.bar(xx+.2,s['predicted_share'],.4,color=COLORS[3],label='Predicted');ax.set(xticks=xx,xticklabels=LABELS,ylabel='Equal coin share',title=f'Reserved {kind}: class mix');ax.legend();plt.setp(ax.get_xticklabels(),rotation=20,ha='right');save(kind+'_class_mix')
 m=test['k']==0;y=test['y'][m];q=p[m];w=weight(test,kind=0)[m];w/=w.sum();fig,axes=plt.subplots(2,3,figsize=(14,8))
 for c,ax in enumerate(axes.flat[:5]):
  for truth,color,label in [(True,COLORS[0],'Actually this class'),(False,COLORS[3],'Other classes')]:
   use=(y==c)==truth
   if use.any():ax.hist(q[use,c],bins=np.linspace(0,1,21),weights=w[use]/w[use].sum(),alpha=.6,color=color,label=label)
  ax.set(title=LABELS[c],xlabel='Predicted probability',ylabel='Within-group mass');ax.legend(fontsize=7)
 axes.flat[-1].axis('off');save('probability_distributions')
 fig,axes=plt.subplots(1,3,figsize=(16,5))
 for c in range(5):
  yy=y==c
  if yy.any() and (~yy).any():
   fpr,tpr,_=roc_curve(yy,q[:,c],sample_weight=w);pr,re,_=precision_recall_curve(yy,q[:,c],sample_weight=w);axes[0].plot(fpr,tpr,color=COLORS[c],label=LABELS[c]);axes[1].plot(re,pr,color=COLORS[c],label=LABELS[c])
  bins=np.minimum((q[:,c]*10).astype(int),9);xx=[];obs=[]
  for b in range(10):
   z=bins==b
   if z.any():xx.append(float(np.average(q[z,c],weights=w[z])));obs.append(float(np.average(yy[z],weights=w[z])))
  axes[2].plot(xx,obs,'o-',color=COLORS[c],label=LABELS[c])
 axes[0].plot([0,1],[0,1],'--',color='gray');axes[2].plot([0,1],[0,1],'--',color='gray')
 for ax,title,xlab,ylab in zip(axes,['One-vs-rest ROC','One-vs-rest precision–recall','Reliability'],['False positive rate','Recall','Mean predicted probability'],['True positive rate','Precision','Observed class share']):ax.set(title=title,xlabel=xlab,ylabel=ylab);ax.legend(fontsize=7)
 save('ranking_and_calibration')
 curves=[r for r in results if r['tag']=='data_size'];fig,ax=plt.subplots(figsize=(8,5))
 for split,color in [('train',COLORS[0]),('validation',COLORS[3])]:ax.plot([r['coins'] for r in curves],[r['fixed_300_'+split]['active']['cross_entropy'] for r in curves],'o-',color=color,label=split)
 ax.set(xlabel='Training coins across 14 days',ylabel='Active equal coin probability loss',title='Learning curve: fixed parameters and 300 rounds');ax.legend();save('data_size_learning_curve')
 fig,axes=plt.subplots(1,2,figsize=(12,5))
 fixed=next(r for r in results if r['name']=='size_1400')
 for ax,r in zip(axes,[fixed,selected]):
  t=r['learning'];ax.plot([v['round'] for v in t],[v['train'] for v in t],'o-',color=COLORS[0],label='train');ax.plot(range(1,301),r['validation_round_loss'],color=COLORS[3],label='validation');ax.axvline(r['selected_round'],linestyle='--',color='gray');ax.set(title=r['name'],xlabel='Boosting rounds',ylabel='Active probability loss');ax.legend()
 save('boosting_learning_curves')
 fig,axes=plt.subplots(2,2,figsize=(12,9))
 for ax,key in zip(axes.flat,['max_depth','min_child_samples','reg_lambda','learning_rate']):
  rr=sorted([r for r in results if r['name'].startswith('complexity_'+key+'_')],key=lambda r:r['parameters'][key]);xx=[r['parameters'][key] for r in rr]
  for split,color in [('train',COLORS[0]),('validation',COLORS[3])]:ax.plot(xx,[r[split]['active']['cross_entropy'] for r in rr],'o-',color=color,label=split)
  ax.plot(xx,[r['fixed_300_validation']['active']['cross_entropy'] for r in rr],'--',color=COLORS[2],label='validation at 300 rounds');ax.set(xlabel=key,ylabel='Active probability loss',title='350 coins; best round and fixed 300');ax.legend()
 save('complexity_curves')
 order=np.argsort(selected['importance']);fig,ax=plt.subplots(figsize=(9,8));ax.barh(np.array(selected['features'])[order],np.array(selected['importance'])[order],color=COLORS[1]);ax.set(xlabel='Split gain (training diagnostic)',title='Selected model feature importance');save('feature_importance')
 table=['| Class | Precision | Recall | F1 | One-vs-rest accuracy | Support |','|---|---:|---:|---:|---:|---:|']
 s=scores['active']
 for c,name in enumerate(LABELS):table.append(f"| {name} | {s['precision'][c]:.3f} | {s['recall'][c]:.3f} | {s['f1'][c]:.3f} | {s['class_one_vs_rest_accuracy'][c]:.3f} | {s['support'][c]} |")
 dayloss=[g['active']['cross_entropy'] for g in json.loads((OUT/'test_metrics.json').read_text())['groups']['day'].values() if 'active' in g]
 text=f"# Multi-day LightGBM results — October 1, 2026\n\nSelected {selection['trial']} at {selection['selected_round']} rounds by active equal-coin validation probability loss. Training 1,400 coins / 14 days; validation 400 / 4 later days; reserved evaluation 400 / 4 later days. Test labels prepared only after selection froze.\n\nReserved active probability loss **{s['cross_entropy']:.4f}**, train-frequency baseline **{base['active']['cross_entropy']:.4f}**. Accuracy **{s['accuracy']:.2%}**, macro-F1 **{s['macro_f1']:.4f}**, Brier **{s['brier']:.4f}**. Day-level probability loss range {min(dayloss):.4f}–{max(dayloss):.4f}; overlapping origins are not independent trials.\n\n"+'\n'.join(table)+'\n\nOne-vs-rest class accuracy counts true negatives and can look high for rare classes. Precision/recall/F1 and support explain the class-specific results. Metrics use equal coin weights unless explicitly marked raw counts. Full quiet, per-coin/day/age, ROC AUC and AP results are in test_metrics.json.\n\nLearning curves compare training and later-coin validation: increasing training fit without validation improvement is evidence of overfitting; both staying weak is consistent with insufficient features, capacity or optimization, without identifying a unique cause. The complexity screen varies one parameter at a time; its points use validation-selected rounds, so this is not a pure fixed-round capacity comparison. All 300 validation round losses are retained.\n\n'
 for name in ['data_size_learning_curve','boosting_learning_curves','complexity_curves','active_confusion_counts','active_confusion_recall','active_class_mix','probability_distributions','ranking_and_calibration','feature_importance']:text+=f'![{name}](plots/{name}.png)\n\n'
 text+='Student PDFs supplied examples of statistics only. This is research on the existing five-minute endpoint target, not a trading win rate or executable strategy. Feature importance is associative, not causal. Later held-out dates may have appeared in historical project work.\n'
 data_audit();(OUT/'REPORT.md').write_text(text);write(OUT/'report_status.json',dict(status='complete',updated=time.time(),plots=len(list((OUT/'plots').glob('*.png')))));print('Report and plots saved',flush=True)
