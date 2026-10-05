"""Independent frozen prediction checks and paired uncertainty; no fitting."""
import json,time,re
from collections import Counter
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.metrics import precision_recall_fscore_support,accuracy_score,log_loss
from .scale import OUT,load,read,write,sha

def main():
 d,rows=load('evaluation');a=d['k']==0;ids=d['ids'][a];y=d['barrier'][a]
 assert Counter(r['day'] for r in rows)=={f'2026-08-{day}':250 for day in (25,26,27,28)}
 counts=np.bincount(ids,minlength=1000);assert (counts>0).all()
 w=1/counts[ids]/1000;results=read(OUT/'results.json');frozen=read(OUT/'frozen_selection.json')
 boot=np.random.default_rng(902).integers(0,1000,(1000,1000));draws={}
 for n in (200,1000,5000):
  folder=OUT/'fits'/str(n);fit=read(folder/'COMPLETE.json');assert sha(folder/'model.txt')==frozen['models'][str(n)]['model_sha256'];assert fit['policy']==frozen['models'][str(n)]['policy']
  p=np.load(folder/'evaluation_predictions.npz')['p'][a];cut=fit['policy']['cutoff'];call=p>=cut;r=results[str(n)]
  pr,rc,f1,_=precision_recall_fscore_support(y,call,sample_weight=w,zero_division=0)
  for key,v in [('precision',pr),('recall',rc),('f1',f1)]:np.testing.assert_allclose(v,r[key],atol=1e-10)
  assert abs(accuracy_score(y,call,sample_weight=w)-r['accuracy'])<1e-10
  assert abs(log_loss(y,p,sample_weight=w)-r['log_loss'])<1e-10
  cm=np.zeros((1000,4));np.add.at(cm,(ids,2*y.astype(int)+call.astype(int)),1/counts[ids]);tn,fp,fn,tp=cm[boot].mean(1).T
  draws[n]=dict(loss=np.array(r['coin_losses'])[boot].mean(1),precision=tp/(tp+fp),recall=tp/(tp+fn),f1=2*tp/(2*tp+fp+fn))
 pairs={f'{hi}_minus_{lo}':{k:dict(mean=float((draws[hi][k]-draws[lo][k]).mean()),ci95=np.quantile(draws[hi][k]-draws[lo][k],[.025,.975]).tolist()) for k in draws[hi]} for lo,hi in [(200,1000),(1000,5000),(200,5000)]}
 write(OUT/'paired_differences.json',pairs)
 fig,axs=plt.subplots(1,3,figsize=(13,4))
 for ax,key in zip(axs,['precision','recall','f1']):
  for i,(label,v) in enumerate(pairs.items()):
   z=v[key];ax.plot([100*t for t in z['ci95']],[i,i],color='#8950b5');ax.plot(100*z['mean'],i,'o',color='#e83e8c')
  ax.axvline(0,color='gray',ls=':');ax.set(yticks=range(3),yticklabels=list(pairs),xlabel='Difference ×100',title=key+' paired coin 95% interval')
 fig.tight_layout();fig.savefig(OUT/'paired_uncertainty.png',dpi=150);plt.close(fig)
 health=[read(p) for p in (OUT/'health').glob('*.json')];health=sorted([h for h in health if 'at' in h and 'local_free_bytes' in h],key=lambda h:h['at'])
 fig,axs=plt.subplots(1,3,figsize=(14,4));xs=[(h['at']-health[0]['at'])/3600 for h in health]
 axs[0].plot(xs,[h.get('cached_coins',np.nan) for h in health],color='#e83e8c');axs[0].set_title('Prepared coin cache count')
 axs[1].plot(xs,[h['local_free_bytes']/2**30 for h in health],color='#8950b5');axs[1].set_title('Local free space (GiB)')
 rss=[]
 for h in health:
  total=0
  for line in h.get('processes','').splitlines():
   parts=line.split(None,5)
   if len(parts)==6 and 'scale_health' not in parts[5] and (' -m alpha.zeta.scale ' in parts[5] or ' -m alpha.zeta.scale_report' in parts[5]):
    try:total+=int(parts[4])
    except ValueError:pass
  rss.append(total/1024**2)
 axs[2].plot(xs,rss,color='#e83e8c');axs[2].set_title('Sampled worker RSS (GiB)')
 for ax in axs:ax.set_xlabel('Hours since first health snapshot')
 fig.tight_layout();fig.savefig(OUT/'resource_progress.png',dpi=150);plt.close(fig)
 write(OUT/'INDEPENDENT_VERIFICATION.json',dict(at=time.time(),day_counts=dict(Counter(r['day'] for r in rows)),all_three_models=True,checks=['frozen model hashes and policies','per-class precision recall F1','accuracy','probability loss','equal coin weights','250 evaluation coins per day'],paired_bootstrap_replicates=1000))
 print(json.dumps(pairs,indent=2))
if __name__=='__main__':main()
