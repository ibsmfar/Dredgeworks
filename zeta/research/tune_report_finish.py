"""Supplement frozen reporting without retraining or selecting models."""
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
OUT=Path('alpha/generated/zeta_tune_20261004_v1')
def read(p):return json.loads(p.read_text())
def main():
 index={};pink='#e83e8c';purple='#8950b5'
 def save(fig,name,caption):
  fig.tight_layout();fig.savefig(OUT/(name+'.png'),dpi=150);plt.close(fig);index[name]=caption
 r=read(OUT/'results.json');pol=r['tuned5000']['frozen_policies'];keys=['0.5','0.6','0.7'];fig,axs=plt.subplots(1,2,figsize=(11,4))
 for key,color in [('precision',purple),('recall',pink),('f1','#bd8fce')]:axs[0].plot(keys,[pol[k][key][1] for k in keys],'o-',color=color,label=key)
 axs[0].legend();axs[0].set(xlabel='Precision floor used on Aug23',ylabel='Actual benchmark score',ylim=(0,1));axs[1].bar(keys,[pol[k]['called_coins'] for k in keys],color=purple);axs[1].set(xlabel='Precision floor used on Aug23',ylabel='Benchmark coins receiving calls');save(fig,'frozen_policies','Policies frozen on Aug23, evaluated unchanged. The requested precision floor is not a benchmark guarantee.')
 samples=[]
 for p in sorted((OUT/'health').glob('*.json')):
  h=read(p);cpu=0;rss=0
  for line in h.get('processes',[]):
   parts=line.split()
   try:cpu+=float(parts[2]);rss+=float(parts[3])/1024**2
   except (ValueError,IndexError):pass
  if 'at' in h:samples.append((h['at'],cpu,rss,h.get('local_free_bytes',np.nan)/1e9))
 if samples:
  a=np.array(sorted(samples));hours=(a[:,0]-a[0,0])/3600;fig,axs=plt.subplots(1,3,figsize=(13,4))
  for ax,j,label in zip(axs,[1,2,3],['Summed process CPU %','Summed process RSS GiB','Local free GB']):ax.plot(hours,a[:,j],color=purple);ax.set(xlabel='Hours since first saved check',ylabel=label)
  save(fig,'sampled_resources','Periodic process snapshots, not continuous peak measurements; RSS can count shared pages more than once.')
 d=read(OUT/'diagnostics.json');features=[x['feature'] for x in d['features']['tuned5000']];corr=np.array(d['training_reference']['correlations']);missing=d['training_reference']['missing'];fig,axs=plt.subplots(1,2,figsize=(16,9));cm=LinearSegmentedColormap.from_list('signed',[purple,'#ffffff',pink]);im=axs[0].imshow(corr,cmap=cm,vmin=-1,vmax=1);axs[0].set(xticks=range(24),yticks=range(24),xticklabels=features,yticklabels=features,title='Training-cache correlation reference');axs[0].tick_params(axis='x',rotation=90,labelsize=6);axs[0].tick_params(axis='y',labelsize=6);fig.colorbar(im,ax=axs[0]);axs[1].barh(features,missing,color=pink);axs[1].set(xlabel='Missing fraction',title='Systematic training-cache sample');save(fig,'feature_quality_reference','Cached training sample, not held-out importance. Undefined constant-feature correlations displayed as zero.')
 if (OUT/'complexity/COMPLETE.json').exists():
  for name,tags,xs in [('leaves',['leaves7','leaves15','leaves31','winner'],[7,15,31,63]),('minleaf',['winner','minleaf1000','minleaf5000'],[200,1000,5000])]:
   fig,axs=plt.subplots(2,2,figsize=(11,8))
   for fold in [1,2]:
    records=[read(OUT/'complexity'/tag/f'fold{fold}.json') for tag in tags]
    for key,color in [('train_loss',purple),('validation_loss',pink)]:axs[fold-1,0].plot(xs,[z[key] for z in records],'o-',label=key,color=color)
    axs[fold-1,0].legend();axs[fold-1,0].set(title=f'Fold {fold}: fixed boosting rounds',xlabel=name,ylabel='Equal-coin probability loss');axs[fold-1,1].plot(xs,[z['policies']['0.5']['recall'] if z['policies']['0.5']['attainable'] else np.nan for z in records],'o-',color=pink);axs[fold-1,1].set(xlabel=name,ylabel='Recall at development precision ≥50%',title=f'Fold {fold}')
   save(fig,'controlled_'+name,'Development-only controlled comparison at fixed winner rounds; leaves and depth vary together. No winner reselection.')
 (OUT/'chart_index_finish.json').write_text(json.dumps(index,indent=2)+'\n');print('Saved',len(index),'charts; complexity complete:',(OUT/'complexity/COMPLETE.json').exists())
if __name__=='__main__':main()
