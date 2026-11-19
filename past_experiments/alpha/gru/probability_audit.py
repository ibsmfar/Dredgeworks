"""Read-only frozen-model probability diagnostics; no fitting or threshold tuning."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import torch
from .quiet import Forecast,FEATURES,SCHEMA,prepare
from .local_cohort import sources
from .run_trial import daily_rate
from .run_quiet import write

EDGES=np.array([0,.05,.10,.15,.20,.30,.50,1.])


def ranking(y,p,w):
    """Weighted ROC AUC (ties .5) and noninterpolated average precision."""
    order=np.argsort(p,kind='stable'); y=y[order]; p=p[order]; w=w[order]
    ends=np.r_[np.flatnonzero(p[1:]!=p[:-1])+1,len(p)]
    starts=np.r_[0,ends[:-1]]
    positive=np.add.reduceat(w*y,starts); negative=np.add.reduceat(w*(1-y),starts)
    pos=positive.sum(); neg=negative.sum()
    auc=float((positive*(np.cumsum(negative)-negative+.5*negative)).sum()/(pos*neg)) if pos and neg else None
    cp=np.cumsum(positive[::-1]); total=np.cumsum((positive+negative)[::-1])
    ap=float((positive[::-1]/pos*cp/total).sum()) if pos else None
    return dict(roc_auc=auc,average_precision=ap)


def quantile(p,w,q):
    order=np.argsort(p,kind='stable')
    return float(p[order][np.searchsorted(np.cumsum(w[order]),q*w.sum(),side='left')])


def summary(y,p,ids,cutoff=None):
    _,inv,counts=np.unique(ids,return_inverse=True,return_counts=True)
    w=1/counts[inv].astype(float); w/=w.sum()
    p=np.asarray(p,dtype=float); y=np.asarray(y,dtype=float)
    if not np.isfinite(p).all() or np.any((p<0)|(p>1)): raise ValueError('Invalid probabilities')
    rate=float(np.dot(w,y)); eps=np.clip(p,1e-12,1-1e-12)
    result=dict(observations=len(y),coins=len(counts),upside_observations=int(y.sum()),
        observed_rate=rate,mean_forecast=float(np.dot(w,p)),binary_brier=float(np.dot(w,(p-y)**2)),
        binary_log_loss=float(-np.dot(w,y*np.log(eps)+(1-y)*np.log1p(-eps))),**ranking(y,p,w))
    bins=[]; ece=0
    for lo,hi in zip(EDGES[:-1],EDGES[1:]):
        mask=(p>=lo)&((p<hi) if hi<1 else (p<=hi)); mass=w[mask].sum()
        row=dict(low=float(lo),high=float(hi),observations=int(mask.sum()),coins=int(len(np.unique(ids[mask]))),mass=float(mass))
        if mass:
            avg=float(np.dot(w[mask],p[mask])/mass); actual=float(np.dot(w[mask],y[mask])/mass)
            row.update(mean_forecast=avg,observed_rate=actual,positive_observations=int(y[mask].sum()))
            ece+=mass*abs(avg-actual)
        bins.append(row)
    result.update(bins=bins,binned_calibration_error=float(ece),score_range=[float(p.min()),float(p.max())])
    threshold=quantile(p,w,.9) if cutoff is None else cutoff
    mask=p>=threshold; mass=w[mask].sum()
    result['high_score_group']=dict(threshold=threshold,mass=float(mass),observations=int(mask.sum()),
        coins=int(len(np.unique(ids[mask]))),mean_forecast=float(np.dot(w[mask],p[mask])/mass) if mass else None,
        observed_rate=float(np.dot(w[mask],y[mask])/mass) if mass else None,
        share_of_upside=float(np.dot(w[mask],y[mask])/rate) if rate else None)
    # Coin-level summaries and cluster-bootstrap uncertainty for the mean Brier.
    per_coin=[]
    for i in np.unique(ids):
        m=ids==i
        per_coin.append(dict(coin_index=int(i),observations=int(m.sum()),observed_rate=float(y[m].mean()),
                             mean_forecast=float(p[m].mean()),binary_brier=float(((p[m]-y[m])**2).mean())))
    result['per_coin']=per_coin
    return result


@torch.no_grad()
def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    if not args.execute: parser.error('--execute required')
    root=Path(__file__).resolve().parents[3]; run=root/'alpha/generated/quiet_20260929_v1'
    out=root/'alpha/generated/quiet_probability_audit_20260930_v1'; out.mkdir(exist_ok=False)
    local=root/'alpha/generated/emerald_cohort_200_local'
    cohort=json.loads((local/'manifest.json').read_text()); original=json.loads((run/'inspection.json').read_text())
    manifest=json.loads((run/'manifest.json').read_text()); models={}; hashes={}
    torch.set_num_threads(1)
    for name in ('gru','mlp'):
        path=run/name/'best.pt'; hashes[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        saved=torch.load(path,map_location='cpu',weights_only=True)
        if saved['schema']!=SCHEMA or tuple(saved['features'])!=FEATURES: raise ValueError('Checkpoint contract mismatch')
        model=Forecast(name); model.load_state_dict(saved['weights']); model.eval(); models[name]=model
    write(out/'protocol.json',dict(target='five-minute return >=20%',weighting='equal coins within active/quiet group',
          bins=EDGES.tolist(),high_group='90th percentile of validation scores, frozen and applied to reused test',
          weights_sha256=hashes,no_retraining=True,no_recalibration=True,no_trading_threshold_selection=True))
    report={}; thresholds={}
    for split in ('validation','test'):
        arrays={k:dict(y=[],ids=[],gru=[],mlp=[]) for k in (0,1)}
        day=cohort['splits'][split]['day']; fx,_=daily_rate(local/f'fx_{day}.json',day)
        for index,(source,row) in enumerate(sources(local,split)):
            write(out/'status.json',dict(status='running',split=split,coin=index+1))
            raw=hashlib.sha256()
            with (local/row['file']).open('rb') as f:
                for block in iter(lambda:f.read(8*1024**2),b''): raw.update(block)
            if raw.hexdigest()!=row['sha256']: raise ValueError('Local raw hash changed')
            coin=prepare(source.transactions,source.coin['mint'],source.graduation,source.coverage_end,fx,row['inspection'])
            check=dict(original[coin.mint]); check.pop('split')
            if coin.audit!=check: raise ValueError('Prepared audit changed')
            predictions={}
            for name,model in models.items():
                hidden=None; values=[]
                for x,_,_,_ in coin.batches():
                    logits,hidden=model(x,hidden); values.append(logits.softmax(-1)[:,4])
                predictions[name]=torch.cat(values).numpy()
            for k in (0,1):
                mask=((coin.y!=-100)&(coin.kinds==k)).numpy(); a=arrays[k]
                a['y'].append((coin.y.numpy()[mask]==4).astype(float)); a['ids'].append(np.full(mask.sum(),index))
                for name in models: a[name].append(predictions[name][mask])
            print(f'Frozen replay {split} {index+1}/50',flush=True)
        report[split]={}
        for k,group in ((0,'active'),(1,'quiet')):
            a={name:np.concatenate(v) for name,v in arrays[k].items()}; report[split][group]={}
            for name in models:
                result=summary(a['y'],a[name],a['ids'],thresholds.get((group,name)))
                if split=='validation': thresholds[group,name]=result['high_score_group']['threshold']
                report[split][group][name]=result
            report[split][group]['constant']=summary(a['y'],np.full(len(a['y']),manifest['activity_prior'][k][4]),a['ids'])
            # Paired coin bootstrap: positive difference means GRU has lower Brier.
            gru=np.array([r['binary_brier'] for r in report[split][group]['gru']['per_coin']])
            rng=np.random.default_rng(7); draws=rng.integers(0,len(gru),(2000,len(gru)))
            comparisons={}
            for name in ('mlp','constant'):
                other=np.array([r['binary_brier'] for r in report[split][group][name]['per_coin']]); delta=other-gru
                comparisons[name]=dict(mean_improvement=float(delta.mean()),coin_bootstrap_95_percentile=np.quantile(delta[draws].mean(1),[.025,.975]).tolist())
            report[split][group]['paired_brier']=comparisons
        write(out/'report.json',report)
    for name,h in hashes.items():
        if hashlib.sha256((run/name/'best.pt').read_bytes()).hexdigest()!=h: raise ValueError('Weights changed')
    write(out/'status.json',dict(status='complete',unchanged_weights=True))
    print('Probability audit complete; no weights or calibration changed.',flush=True)


if __name__=='__main__': main()
