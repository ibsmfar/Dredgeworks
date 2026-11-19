"""Paired coin-bootstrap diagnostics, conditional on frozen fitted policies."""
import json
import numpy as np
from .history_trial import OUT,BASE,STAGES,write

def run():
    d=dict(np.load(BASE/'later_validation.npz'));pol=json.loads((OUT/'frozen_policies.json').read_text())['policies']
    ids=np.unique(d['ids']);stats={};rng=np.random.default_rng(7);draws=rng.integers(0,len(ids),(1000,len(ids)))
    for s in STAGES:
        p=np.load(OUT/f'{s}_predictions.npz')['p'];a=[]
        cutoff=pol[s]['0.5'].get('cutoff')
        for coin in ids:
            m=(d['ids']==coin)&(d['k']==0);y=d['barrier'][m];q=np.clip(p[m],1e-15,1-1e-15)
            loss=np.mean(-y*np.log(q)-(1-y)*np.log1p(-q))
            if cutoff is None:a.append([loss,np.nan,np.nan,np.nan]);continue
            pred=q>=cutoff;a.append([loss,np.mean(pred&(y==1)),np.mean(pred&(y==0)),np.mean(~pred&(y==1))])
        a=np.array(a);boot=a[draws].mean(1);tp,fp,fn=boot[:,1:].T
        precision=np.divide(tp,tp+fp,out=np.zeros(len(tp)),where=(tp+fp)>0);recall=np.divide(tp,tp+fn,out=np.zeros(len(tp)),where=(tp+fn)>0)
        f1=np.divide(2*tp,2*tp+fp+fn,out=np.zeros(len(tp)),where=(2*tp+fp+fn)>0)
        stats[s]=np.column_stack([boot[:,0],precision,recall,f1])
    result={}
    for i,s in enumerate(STAGES):
        refs=['baseline'] if i else []
        if i>1:refs.append(STAGES[i-1])
        result[s]={}
        for ref in refs:
            a=stats[s]-stats[ref]
            result[s][ref]={k:np.quantile(a[:,j],[.025,.5,.975]).tolist() for j,k in enumerate(['loss_change','precision_change','recall_change','f1_change'])}
    write(OUT/'paired_uncertainty.json',dict(draws=1000,unit='whole coin, paired',limitations='Conditional on models and selected policies; no new-day, selection, or multiple-comparison adjustment. No policy entries must not be interpreted.',deltas=result));print(json.dumps(result,indent=2))
if __name__=='__main__':run()
