"""Full-swap replay and staged context experiment; raw archives are read-only."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'): os.environ[key]='2'
import json,time,fcntl,traceback,math
from pathlib import Path
from dataclasses import asdict
import numpy as np
from alpha.lightgbm.fixed_trial import sha
ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1'
_base_protocol=json.loads((BASE/'protocol.json').read_text())
PARAMS=_base_protocol['parameters'];FEATURES=_base_protocol['features']
def write(path,value):
    path=Path(path);tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n');tmp.replace(path)
OUT=ROOT/'alpha/generated/barrier_history_20261002_v1'
CACHE=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'
STAGES=['baseline','transaction','partial_history','momentum','activity','bands']

def status(stage,**kw):
    write(OUT/'status.json',dict(stage=stage,pid=os.getpid(),updated=time.time(),**kw));print(stage,json.dumps(kw),flush=True)

def raw_coin(row,windows,indices):
    from alpha.gru.archive import CoinSource,helpers
    from alpha.gru.features import Swap
    path=OUT/'swaps'/f"{row['mint']}.jsonl";meta=path.with_suffix('.meta.json')
    if meta.exists():
        m=json.loads(meta.read_text());assert sha(path)==m['sha256']
        txs=[]
        with path.open() as f:
            for line in f:txs.append([Swap(**v) for v in json.loads(line)])
        return txs
    s=helpers();loc={}
    for w in windows:
        policy=w['policy_version']
        if policy not in indices:
            idx=json.loads((CACHE/'indexes'/f'{policy}.json').read_text())
            from datetime import date
            manifest=s.validate_existing(s.ARCHIVE,policy,date.fromisoformat(row['day']),deep=False)
            folder=s.ARCHIVE/'raw_day_shards'/policy/row['day'];p=folder/manifest['shard']['file'];st=p.stat()
            assert st.st_size==idx['bytes'] and st.st_mtime_ns==idx['mtime_ns']
            assert sha(folder/'archive.manifest.json')==idx['manifest_sha256']
            indices[policy]=(p,idx)
        p,idx=indices[policy];loc[w['id']]=[(n,p,o) for n,o in idx['locations'][str(w['id'])]]
    source=CoinSource(row['day'],windows[0],windows,loc)
    txs=list(source.transactions());old=json.loads(Path(row['path']).with_suffix('.json').read_text())
    assert len(txs)==old['transactions'] and sum(map(len,txs))==old['swaps']
    tmp=path.with_suffix('.tmp')
    with tmp.open('w') as f:
        for tx in txs:f.write(json.dumps([asdict(v) for v in tx],separators=(',',':'))+'\n')
    tmp.replace(path);write(meta,dict(sha256=sha(path),swaps=old['swaps'],transactions=len(txs),source_cache_sha256=row['sha256'],non_swap_transfers=source.non_swap_transfers))
    return txs

def matrix(x,t,ends,txsize,begin,buy,net):
    """Causal batch replay; prefix equivalence is checked. No labels enter here."""
    n=len(x);ii=np.arange(n);names=list(FEATURES);z=x[:,:25].astype(float).copy()
    # Model current action is the completed transaction, not its final swap.
    z[:,0]=np.sign(net)*np.log1p(np.abs(net));z[:,1]=np.nan # removed, not a zero surrogate
    lasttx=np.maximum.accumulate(np.where(ends,ii,-1));prev=np.r_[-1,lasttx[:-1]]
    before=np.maximum(begin-1,0)
    z[ends,2]=x[ends,7]-x[before[ends],7]
    z[ends&(prev<0),2]=0
    gap=np.where(prev>=0,t-t[np.maximum(prev,0)],0)
    z[ends,3]=np.log1p(gap[ends])
    names[0]='transaction_net_usd_signed_log1p';names[2]='transaction_price_change_log';names[3]='elapsed_since_prior_transaction_log1p'
    keep=[j for j in range(25) if j!=1];blocks={'transaction':(z[:,keep].copy(),[names[j] for j in keep])}
    additions=[];an=[]
    # Covered wall-clock starts at graduation, not first trade. Price starts at first mark.
    for w in (30,120,150,300,600):
        duration=np.minimum(np.maximum(t,0),w)
        additions.extend([duration/w,(t>=w).astype(float)]);an.extend([f'coverage_{w}s',f'full_history_{w}s'])
    for col in (22,23):
        r=np.expm1(x[:,col].astype(float));recent=np.minimum(t,30);prior=np.clip(t-30,0,120)
        corrected=np.divide(r*prior,4*recent,out=np.full(n,np.nan),where=(recent>0)&(prior>0))
        z[:,col]=np.log1p(corrected)
    # No activity and no coverage must not be conflated.
    z[t<=0,24]=np.nan
    # Missing buy share/volatility when not estimable, rather than artificial neutrality.
    for col,vcol in ((15,14),(17,16)):z[x[:,vcol]<=0,col]=np.nan
    pc=np.r_[0,np.cumsum(ends)];l120=np.minimum(np.searchsorted(t,t-120,side='right'),ii+1)
    count=pc[ii+1]-pc[l120];z[count<3,20]=np.nan
    additions.append(count);an.append('observed_transaction_count120')
    partial=np.column_stack([z[:,keep],*additions]);pn=[names[j] for j in keep]+an
    blocks['partial_history']=(partial,pn)
    # Non-overlapping past segments: (t-b,t-a], current includes only prefix rows.
    prefq=np.r_[0.,np.cumsum(np.expm1(x[:,1].astype(float)))];prefb=np.r_[0.,np.cumsum(buy)]
    segs=[];mom=[];mn=[];flow=[];fn=[]
    for a,b in ((0,30),(30,120),(120,600)):
        right=ii+1 if a==0 else np.minimum(np.searchsorted(t,t-a,side='right'),ii+1)
        left=np.minimum(np.searchsorted(t,t-b,side='right'),right)
        dur=np.clip(t-a,0,b-a);valid=dur>0
        endidx=np.maximum(right-1,0);startidx=np.maximum(left-1,0)
        ret=x[endidx,7]-x[startidx,7]
        ret=np.where(valid&(right>0),ret,np.nan)
        # Return is first-observed-price anchored until a full window exists.
        pdur=np.minimum(dur,np.maximum(t-a-t[0],0))
        rate=np.divide(ret*60,pdur,out=np.full(n,np.nan),where=pdur>0)
        tag=f'{a}_{b}s';mom.extend([rate,dur/(b-a)]);mn.extend([f'price_log_return_per_min_{tag}',f'segment_coverage_{tag}'])
        total=np.maximum(prefq[right]-prefq[left],0);bv=np.clip(prefb[right]-prefb[left],0,total);cnt=pc[right]-pc[left]
        vr=np.divide(total,dur,out=np.full(n,np.nan),where=valid);tr=np.divide(cnt,dur,out=np.full(n,np.nan),where=valid)
        bs=np.divide(bv,total,out=np.full(n,np.nan),where=valid&(total>1e-9))
        flow.extend([np.log1p(vr),np.log1p(tr),bs]);fn.extend([f'volume_rate_log1p_{tag}',f'transaction_rate_log1p_{tag}',f'buy_share_{tag}']);segs.append((rate,vr,tr,bs))
    for j in (1,2):mom.append(segs[0][0]-segs[j][0]);mn.append(f'price_acceleration_recent_vs_segment{j}')
    momentum=np.column_stack([partial,*mom]);mnames=pn+mn;blocks['momentum']=(momentum,mnames)
    for j in (1,2):
        # Differences of log1p rates avoid unstable division by near-zero activity.
        for k,label in ((1,'volume'),(2,'transactions')):
            flow.append(np.log1p(segs[0][k])-np.log1p(segs[j][k]));fn.append(f'{label}_rate_log_contrast_recent_vs_segment{j}')
        flow.append(segs[0][3]-segs[j][3]);fn.append(f'buy_share_change_recent_vs_segment{j}')
    blocks['activity']=(np.column_stack([momentum,*flow]),mnames+fn)
    return blocks

def bands(x,t,take):
    out=[];names=[]
    for window in (300,600):
        total=np.zeros(len(take));sq=total.copy();maxstale=total.copy()
        # Query-relative equally spaced clock samples; current sample never sees later tied rows.
        for lag in range(0,window,5):
            query=t[take]-lag;pos=np.minimum(np.searchsorted(t,query,side='right')-1,take);valid=pos>=0;pos=np.maximum(pos,0)
            price=np.exp(x[pos,7].astype(float));price[~valid]=np.nan
            total+=price;sq+=price*price
            stale=query-t[pos]+np.expm1(x[pos,10].astype(float));maxstale=np.maximum(maxstale,stale)
        count=window//5;mean=total/count;std=np.sqrt(np.maximum(sq/count-mean**2,0));full=(t[take]-t[0]>=window)
        pct=np.divide(np.exp(x[take,7])-mean+2*std,4*std,out=np.full(len(take),np.nan),where=full&(std>1e-12))
        width=np.where(full,4*std/mean,np.nan);flat=full&(std<=1e-12)
        out.extend([pct,width,np.where(full,np.log1p(maxstale),np.nan),flat.astype(float)])
        names.extend([f'bb_percent_b_{window}s',f'bb_bandwidth_{window}s',f'bb_max_staleness_log1p_{window}s',f'bb_flat_{window}s'])
    return np.column_stack(out),names

def prepare_coin(row,txs,split,old):
    from alpha.gru.quiet import prepare
    from alpha.lightgbm.fixed_trial import extras
    from alpha.lightgbm.multiday_data import context
    fx=json.loads((CACHE/f"fx_{row['day']}.json").read_text())['usd_per_quote']
    c=prepare(lambda:iter(txs),row['mint'],row['start'],row['end'],fx)
    audit=json.loads(Path(row['path']).with_suffix('.json').read_text());assert c.audit['digest']==audit['digest']
    x=c.x.numpy();t=np.rint(x[:,5].astype(float)*43200).astype(np.int64);real=np.flatnonzero(x[:,9]==1)
    ends=np.zeros(len(x),bool);size=np.zeros(len(x));begin=np.arange(len(x));buy=np.zeros(len(x));net=np.zeros(len(x));offset=0
    for tx in txs:
        idx=real[offset:offset+len(tx)];end=idx[-1];ends[end]=True;begin[end]=idx[0]
        q=np.array([s.quote_amount*fx for s in tx]);b=np.array([s.buy for s in tx]);size[end]=q.sum();net[end]=q[b].sum()-q[~b].sum();buy[idx]=q*b;offset+=len(tx)
    full=np.concatenate([x,extras(x,t,ends),context(x,t,ends,size,begin)],axis=1)
    good=c.y.numpy()!=-100
    with np.load(row['path']) as z:
        np.testing.assert_array_equal(t[good],z['age']);np.testing.assert_allclose(full[good],z['x'],rtol=1e-6,atol=1e-6,equal_nan=True)
    eligible=good&(t<row['end']-row['start']-600);active=np.flatnonzero(eligible&(c.kinds.numpy()==0));quiet=np.flatnonzero(eligible&(c.kinds.numpy()==1))
    if split=='train' and len(active)>1000:active=active[np.linspace(0,len(active)-1,1000,dtype=int)]
    take=np.sort(np.r_[active,quiet]);np.testing.assert_array_equal(t[take],old['age']);np.testing.assert_allclose(full[take,:25],old['x'],equal_nan=True,rtol=1e-6,atol=1e-6)
    blocks=matrix(full,t,ends,size,begin,buy,net);selected={s:v[take].astype(np.float32) for s,(v,n) in blocks.items()};names={s:n for s,(v,n) in blocks.items()}
    bb,bn=bands(full,t,take);selected['bands']=np.column_stack([selected['activity'],bb]).astype(np.float32);names['bands']=names['activity']+bn
    multi=np.zeros(len(x),bool);multi[ends]=np.array([len(tx)>1 for tx in txs]);selected['multi']=multi[take]
    for v in selected.values():assert not np.isinf(v).any()
    return selected,names,dict(swaps=sum(map(len,txs)),transactions=len(txs),multi_transactions=int(multi.sum()),retained_rows=len(take),baseline_replay_verified=True)

def run(mode):
    if mode=='fit':
        import lightgbm as lgb
        from .small_trial import weights,scores,decision,thresholds
    OUT.mkdir(exist_ok=True);(OUT/'swaps').mkdir(exist_ok=True);(OUT/'coins').mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (OUT/'COMPLETE.json').exists():return
        started=time.time()
        try:
            protocol=json.loads((BASE/'protocol.json').read_text());candidates=json.loads((CACHE/'candidates.json').read_text())
            lookup={ws[0]['mint']:ws for days in candidates.values() for rows in days.values() for ws in rows};indices={};names=None
            plan=dict(target='+20% before -10% within 300 seconds',stages=STAGES,parameters=PARAMS,rounds=274,source_protocol_sha256=sha(BASE/'protocol.json'),code_sha256=sha(Path(__file__)),scope='Same 200/50/50/50 pilot, original labels and sampling, all swaps replayed. Fixed tree count; no tuning. Later coins exposed development; reserved labels unopened.',clock_bands='5-second as-of marks, 5/10 minute lookback; full price history required; explicit stale/flat handling',partial='Coverage begins at graduation; returns anchored at first observed price; correction includes unavailable buy-share and insufficient volatility handling',deferred=['activity sampling','CUSUM','dynamic barriers','neural hybrids'])
            if (OUT/'protocol.json').exists():assert json.loads((OUT/'protocol.json').read_text())==plan
            else:write(OUT/'protocol.json',plan)
            data={};matrices={};multis={};audits=[]
            for split,rows in protocol['splits'].items():
                p=BASE/f'{split}.npz';assert sha(p)==json.loads((BASE/f'{split}_data.json').read_text())['sha256'];d=dict(np.load(p));data[split]=d;pieces={s:[] for s in STAGES[1:]};multi=[]
                for i,row in enumerate(rows):
                    status('preparing',split=split,coin=i+1,total=len(rows),mint=row['mint'])
                    dest=OUT/'coins'/f"{row['mint']}.npz";meta=dest.with_suffix('.json')
                    if meta.exists():
                        info=json.loads(meta.read_text());assert sha(dest)==info['sha256'];z=dict(np.load(dest));names=info['names'];audit=info['audit']
                    else:
                        assert mode=='prepare', 'Missing prepared coin; run preparation first'
                        assert sha(row['path'])==row['sha256'];txs=raw_coin(row,lookup[row['mint']],indices);m=d['ids']==i
                        z,names,audit=prepare_coin(row,txs,split,{k:v[m] for k,v in d.items()});np.savez_compressed(dest,**z);write(meta,dict(sha256=sha(dest),names=names,audit=audit))
                    for s in pieces:pieces[s].append(z[s])
                    multi.append(z['multi']);audits.append(dict(mint=row['mint'],split=split,**audit))
                matrices[split]={s:np.concatenate(v) for s,v in pieces.items()};multis[split]=np.concatenate(multi)
            write(OUT/'replay_audit.json',audits);write(OUT/'feature_names.json',names)
            if mode=='prepare':status('prepared',coins=len(audits));return
            models={};policies={};w=weights(data['train']);w*=len(w)/w.sum()
            for stage in STAGES:
                status('fitting',variant=stage)
                if stage=='baseline':model=lgb.Booster(model_file=str(BASE/'barrier_model.txt'))
                else:
                    ds=lgb.Dataset(matrices['train'][stage],label=data['train']['barrier'],weight=w,feature_name=names[stage]);model=lgb.train(PARAMS,ds,num_boost_round=274);model.save_model(str(OUT/f'{stage}.txt'))
                models[stage]=model;x=data['threshold_selection']['x'] if stage=='baseline' else matrices['threshold_selection'][stage]
                policies[stage]=thresholds(data['threshold_selection'],model.predict(x),protocol['splits']['threshold_selection'],'barrier')
            write(OUT/'frozen_policies.json',dict(frozen_at=time.time(),policies=policies,later_scored=False))
            results={}
            for stage,model in models.items():
                status('scoring',variant=stage);rr={}
                for split,d in data.items():
                    x=d['x'] if stage=='baseline' else matrices[split][stage];p=model.predict(x)
                    rr[split]=dict(scores=scores(d,d['barrier'],p),policies={f:decision(d,d['barrier'],p,v['cutoff']) for f,v in policies[stage].items() if v['attainable']},quiet=scores(d,d['barrier'],p,1))
                    if split=='later_validation':
                        np.savez_compressed(OUT/f'{stage}_predictions.npz',p=p)
                        cuts={'under2m':d['age']<120,'2to10m':(d['age']>=120)&(d['age']<600),'over10m':d['age']>=600,'multi_swap':multis[split],'single_swap':~multis[split]}
                        cuts.update({day:np.isin(d['ids'],[i for i,r in enumerate(protocol['splits'][split]) if r['day']==day]) for day in sorted({r['day'] for r in protocol['splits'][split]})})
                        rr[split]['slices']={}
                        for label,m in cuts.items():
                            sub={k:v[m] for k,v in d.items()}
                            if not len(sub['ids']):continue
                            rr[split]['slices'][label]=dict(scores=scores(sub,sub['barrier'],p[m]),policies={f:decision(sub,sub['barrier'],p[m],v['cutoff']) for f,v in policies[stage].items() if v['attainable']})
                results[stage]=rr
            write(OUT/'results.json',results)
            original=json.loads((BASE/'results.json').read_text())['barrier']['later_validation']['own_target']['active']
            for metric in ('log_loss','average_precision','auc'):np.testing.assert_allclose(results['baseline']['later_validation']['scores'][metric],original[metric],atol=1e-12)
            assert (CACHE/'structural_review_hold.json').exists()
            write(OUT/'COMPLETE.json',dict(seconds=time.time()-started,new_fits=5,all_swaps_replayed=True,baseline_reproduced=True,reserved_labels_loaded=False));status('complete')
        except BaseException as e:status('failed',error=str(e),traceback=traceback.format_exc());raise

if __name__=='__main__':
    import sys
    run(sys.argv[1])
