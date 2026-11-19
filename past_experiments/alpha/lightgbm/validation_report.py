"""Validation-only interim plots, independent of the reserved test hold."""
import json,time
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.metrics import precision_recall_curve,roc_curve
from alpha.lightgbm.multiday_experiments import OUT,LABELS,weight,grouped,rows,write,sha
from alpha.lightgbm.multiday_report import COLORS,CMAP

def report():
 rr=json.loads((OUT/'results.json').read_text());base=next(r for r in rr if r['name']=='size_1400');folder=OUT/'validation_plots';folder.mkdir(exist_ok=True)
 def save(name):plt.tight_layout();plt.savefig(folder/(name+'.png'),dpi=160);plt.close()
 curves=[r for r in rr if r['tag']=='data_size'];fig,ax=plt.subplots(figsize=(8,4.8))
 for split,col in [('train',COLORS[0]),('validation',COLORS[3])]:ax.plot([r['coins'] for r in curves],[r['fixed_300_'+split]['active']['cross_entropy'] for r in curves],'o-',color=col,label=split)
 ax.set(xlabel='Training coins spread across 14 days',ylabel='Probability loss — lower is better',title='More data: same settings and 300 rounds');ax.legend();save('learning_by_coins')
 fig,axes=plt.subplots(1,2,figsize=(12,4.6))
 for ax,r in zip(axes,[base,next(r for r in rr if r['name']=='complexity_max_depth_8')]):
  t=r['learning'];ax.plot([a['round'] for a in t],[a['train'] for a in t],'o-',color=COLORS[0],label='Train');ax.plot(range(1,301),r['validation_round_loss'],color=COLORS[3],label='Validation');ax.axvline(r['selected_round'],color='gray',ls='--');ax.set(title=r['name'],xlabel='Boosting rounds',ylabel='Probability loss');ax.legend()
 save('learning_by_rounds')
 fig,axes=plt.subplots(2,2,figsize=(11,8))
 for ax,key in zip(axes.flat,['max_depth','min_child_samples','reg_lambda','learning_rate']):
  values=sorted([r for r in rr if r['name'].startswith('complexity_'+key+'_')],key=lambda r:r['parameters'][key]);xx=[r['parameters'][key] for r in values]
  for split,col in [('train',COLORS[0]),('validation',COLORS[3])]:ax.plot(xx,[r[split]['active']['cross_entropy'] for r in values],'o-',color=col,label=split+' at best round')
  ax.plot(xx,[r['fixed_300_validation']['active']['cross_entropy'] for r in values],'--',color=COLORS[2],label='Validation at 300');ax.set(xlabel=key,ylabel='Probability loss',title='350-coin controlled screen');ax.legend(fontsize=7)
 save('complexity')
 s=base['validation']['active'];fig,ax=plt.subplots(figsize=(10,5));xx=np.arange(5)
 for off,key,col in [(-.25,'precision',COLORS[0]),(0,'recall',COLORS[2]),(.25,'f1',COLORS[4])]:ax.bar(xx+off,s[key],.25,color=col,label=key)
 ax.set(xticks=xx,xticklabels=LABELS,ylim=(0,1.05),ylabel='Score',title='1,400-coin control: validation by class');plt.setp(ax.get_xticklabels(),rotation=18,ha='right');ax.legend();save('per_class')
 cm=np.array(s['confusion_equal_coin']);cm=np.divide(cm,cm.sum(1,keepdims=True),out=np.zeros_like(cm),where=cm.sum(1,keepdims=True)>0);fig,ax=plt.subplots(figsize=(8,6));im=ax.imshow(cm,cmap=CMAP,vmin=0,vmax=1);ax.set(xticks=xx,yticks=xx,xticklabels=LABELS,yticklabels=LABELS,xlabel='Predicted bucket',ylabel='Actual bucket',title='Validation confusion: fraction of each actual class');plt.setp(ax.get_xticklabels(),rotation=30,ha='right')
 for a in range(5):
  for b in range(5):ax.text(b,a,f'{cm[a,b]:.0%}',ha='center',va='center',color='white' if cm[a,b]>.6 else '#381244')
 fig.colorbar(im,ax=ax);save('confusion')
 with np.load(OUT/'trials/size_1400/validation_probabilities.npz') as z:d={k:z[k] for k in ['y','k','ids']};p=z['p']
 m=d['k']==0;w=weight(d,kind=0)[m];w/=w.sum();y=d['y'][m];p=p[m];fig,ax=plt.subplots(figsize=(8,5))
 for c,col in [(3,COLORS[3]),(4,COLORS[0])]:
  pr,re,_=precision_recall_curve(y==c,p[:,c],sample_weight=w);ax.plot(re,pr,color=col,label=LABELS[c]);ax.axhline(w@(y==c),ls=':',color=col,alpha=.6)
 ax.set(xlabel='Recall: fraction of actual gains caught',ylabel='Precision: fraction of gain calls correct',title='Gain recognition: threshold tradeoff',xlim=(0,1),ylim=(0,1));ax.legend();save('gain_precision_recall')
 fig,axes=plt.subplots(1,2,figsize=(11,4.5))
 for ax,c in zip(axes,[3,4]):
  for truth,col,label in [(True,COLORS[0],'Actually this gain class'),(False,COLORS[3],'Other outcomes')]:
   use=(y==c)==truth;ax.hist(p[use,c],bins=np.linspace(0,1,26),weights=w[use]/w[use].sum(),alpha=.6,color=col,label=label)
  ax.set(title=LABELS[c],xlabel='Predicted probability',ylabel='Within-group share');ax.legend(fontsize=8)
 save('gain_probability_distributions')
 selection=json.loads((OUT/'selection.json').read_text());assert sha(selection['model'])==selection['model_sha256']
 selected=next(r for r in rr if r['name']==selection['trial']);s=selected['validation']['active']
 with np.load(OUT/'trials'/selected['name']/'validation_probabilities.npz') as z:d={k:z[k] for k in ['y','k','ids','age']};p=z['p']
 d['rows']=rows('validation');groups=grouped(d,p)
 write(OUT/'validation_metrics.json',dict(trial=selected['name'],model=selected['validation'],baseline=selected['baseline_validation'],groups=groups,coin_index=d['rows'],reserved_test_loaded=False,updated=time.time()))
 m=d['k']==0;w=weight(d,kind=0)[m];w/=w.sum();y=d['y'][m];q=p[m]
 fig,axes=plt.subplots(1,3,figsize=(16,5))
 for c in range(5):
  yy=y==c;fpr,tpr,_=roc_curve(yy,q[:,c],sample_weight=w);pr,re,_=precision_recall_curve(yy,q[:,c],sample_weight=w)
  axes[0].plot(fpr,tpr,color=COLORS[c],label=LABELS[c]);axes[1].plot(re,pr,color=COLORS[c],label=LABELS[c])
  bins=np.minimum((q[:,c]*10).astype(int),9);xx=[];obs=[]
  for b in range(10):
   use=bins==b
   if use.any():xx.append(np.average(q[use,c],weights=w[use]));obs.append(np.average(yy[use],weights=w[use]))
  axes[2].plot(xx,obs,'o-',color=COLORS[c],label=LABELS[c])
 axes[0].plot([0,1],[0,1],'--',color='gray');axes[2].plot([0,1],[0,1],'--',color='gray')
 for ax,title,xlab,ylab in zip(axes,['Selected control: ROC','Selected control: precision–recall','Selected control: reliability'],['False positive rate','Recall','Mean predicted probability'],['True positive rate','Precision','Observed class share']):ax.set(title=title,xlabel=xlab,ylabel=ylab);ax.legend(fontsize=7)
 save('selected_ranking_calibration')
 fig,ax=plt.subplots(figsize=(9,8));order=np.argsort(selected['importance']);ax.barh(np.array(selected['features'])[order],np.array(selected['importance'])[order],color=COLORS[1]);ax.set(xlabel='Training split gain — association, not causality',title='Selected control: feature importance');save('selected_importance')
 fig,axes=plt.subplots(1,2,figsize=(12,4.6))
 for ax,key in zip(axes,['day','age']):
  entries=[(name,g['active']) for name,g in groups[key].items() if 'active' in g];xx=np.arange(len(entries))
  ax.plot(xx,[g['cross_entropy'] for _,g in entries],'o-',color=COLORS[0]);ax.set(xticks=xx,xticklabels=[name for name,_ in entries],ylabel='Probability loss',title='Selected control by '+key);plt.setp(ax.get_xticklabels(),rotation=25,ha='right')
 save('selected_day_age')
 fig,ax=plt.subplots(figsize=(10,5));xx=np.arange(5)
 for off,key,col in [(-.25,'precision',COLORS[0]),(0,'recall',COLORS[2]),(.25,'f1',COLORS[4])]:ax.bar(xx+off,s[key],.25,color=col,label=key)
 ax.set(xticks=xx,xticklabels=LABELS,ylim=(0,1.05),ylabel='Score',title='Selected control: validation by class');plt.setp(ax.get_xticklabels(),rotation=18,ha='right');ax.legend();save('selected_per_class')
 lines=['# Validation experiment report — October 1, 2026','',f'{len(rr)} completed fits. Training: 1,400 coins / 14 days. Validation: 400 coins / four later days. Reserved evaluation has not been loaded. These development results informed selection; they are not independent final-test results.', '',f"The original probability-loss selection is **{selected['name']}**, at **{selected['selected_round']} rounds**: loss **{s['cross_entropy']:.4f}**, train-frequency baseline **{selected['baseline_validation']['active']['cross_entropy']:.4f}**, accuracy **{s['accuracy']:.2%}**, macro-F1 **{s['macro_f1']:.4f}**. This selection is a control result; it does not satisfy the user's new gain-precision objective. Reserved evaluation remains intentionally held.", '', '| Class | Precision | Recall | F1 | One-vs-rest accuracy | Raw support |','|---|---:|---:|---:|---:|---:|']
 for c,name in enumerate(LABELS):lines.append(f"| {name} | {s['precision'][c]:.3f} | {s['recall'][c]:.3f} | {s['f1'][c]:.3f} | {s['class_one_vs_rest_accuracy'][c]:.3f} | {s['support'][c]} |")
 lines+=['','Class accuracy includes true negatives and can conceal weak minority recognition. Scores use equal-coin weights; support is raw observation count, not independent trials. Full active/quiet, per-coin/day/age, Brier, AUC, AP, probability means and confusion counts are saved in validation_metrics.json. Overlapping five-minute outcomes are dependent; day/age plots are descriptive rather than confidence intervals.','','| Model | Train loss | Validation loss | Macro-F1 |','|---|---:|---:|---:|']
 for r in rr:
  a=r['train']['active'];b=r['validation']['active'];lines.append(f"| {r['name']} | {a['cross_entropy']:.4f} | {b['cross_entropy']:.4f} | {b['macro_f1']:.4f} |")
 lines+=['','Scores use active equal-coin weights; class metrics refer to most-probable-bucket predictions. Data-size curves fix parameters and rounds; complexity curves distinguish best-round scores from fixed-300 scores. The control is the anchor for class and probability plots so incremental model changes do not silently change the example.','','The 350-coin depth-8 fit overfits: training loss keeps improving after its best validation round. Increasing coin diversity improves validation probability loss modestly, but gain recall remains poor. Existing context and tuning screens have not established strong gain recognition. Precision-recall curves expose the tradeoff rather than hiding it behind overall accuracy.','']
 for name in ['learning_by_coins','learning_by_rounds','complexity','per_class','confusion','gain_precision_recall','gain_probability_distributions','selected_per_class','selected_ranking_calibration','selected_day_age','selected_importance']:lines += [f'![{name}](validation_plots/{name}.png)','']
 (OUT/'VALIDATION_REPORT.md').write_text('\n'.join(lines));(OUT/'validation_report_status.json').write_text(json.dumps(dict(updated=time.time(),fits=len(rr),plots=11,reserved_test_loaded=False),indent=2));print('Validation report, grouped metrics and eleven plots saved')
if __name__=='__main__':report()
