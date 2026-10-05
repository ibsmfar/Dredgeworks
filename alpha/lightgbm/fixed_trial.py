"""One fixed LightGBM trial on frozen Alpha train/validation coins."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[key]='2'
import argparse, hashlib, json, time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'alpha/generated/lightgbm_fixed_20261001_v1'
CACHE=ROOT/'alpha/generated/search_20260930_v1/inputs.pt'
EXTRA=['return_30s_log','return_120s_log','return_300s_log','volume_30s_log1p','buy_share_30s','volume_120s_log1p','buy_share_120s','transaction_count_30s_log1p','transaction_count_120s_log1p','volatility_120s']
PARAMS=dict(objective='multiclass',num_class=5,n_estimators=300,learning_rate=.04,num_leaves=15,max_depth=5,min_child_samples=200,subsample=.8,subsample_freq=1,colsample_bytree=.8,reg_alpha=1.,reg_lambda=5.,random_state=7,n_jobs=2,deterministic=True,force_col_wise=True,verbosity=-1)
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(8*1024**2),b''):h.update(b)
    return h.hexdigest()
def write(name,d):
    p=OUT/name;tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(d,indent=2,allow_nan=False)+'\n');tmp.replace(p)
def extras(x,ts,ends):
    """Only current/past rows. Windows (t-window,t]; young anchors use first mark."""
    n=len(x);idx=np.arange(n);p=x[:,7].astype(np.float64);q=np.expm1(x[:,1].astype(np.float64));b=q*x[:,0]
    def prefix(v):return np.r_[0.,np.cumsum(v)]
    pq,pb,pc=prefix(q),prefix(b),prefix(ends.astype(float))
    # Price increments between transaction-end marks, excluding internal execution swings.
    marks=np.flatnonzero(ends);dr=np.zeros(n);dc=np.zeros(n)
    if len(marks)>1:dr[marks[1:]]=np.diff(p[marks]);dc[marks[1:]]=1
    ps,ps2,pn=prefix(dr),prefix(dr*dr),prefix(dc)
    last=np.maximum.accumulate(np.where(ends,idx,0));columns=[]
    for w in (30,120,300):
        left=np.minimum(np.searchsorted(ts,ts-w,side='right'),idx+1)
        anchor=last[np.maximum(left-1,0)];columns.append(p-p[anchor])
    for w in (30,120):
        left=np.minimum(np.searchsorted(ts,ts-w,side='right'),idx+1)
        total=np.maximum(pq[idx+1]-pq[left],0);buy=np.clip(pb[idx+1]-pb[left],0,total)
        columns.extend([np.log1p(total),np.divide(buy,total,out=np.full(n,.5),where=total>1e-9)])
    for w in (30,120):
        left=np.minimum(np.searchsorted(ts,ts-w,side='right'),idx+1)
        columns.append(np.log1p(np.maximum(pc[idx+1]-pc[left],0)))
    left=np.minimum(np.searchsorted(ts,ts-120,side='right'),idx+1);count=pn[idx+1]-pn[left]
    mean=np.divide(ps[idx+1]-ps[left],count,out=np.zeros(n),where=count>0)
    variance=np.divide(ps2[idx+1]-ps2[left],count,out=np.zeros(n),where=count>0)-mean**2
    columns.append(np.sqrt(np.maximum(variance,0)))
    z=np.stack(columns,1).astype(np.float32);assert np.isfinite(z).all();return z

def checks():
    x=np.zeros((7,11),np.float32);x[:,0]=[1,0,1,0,1,1,0];x[:,1]=np.log1p([2,3,4,0,5,6,0]);x[:,7]=np.log([1,2,1.5,1.5,3,4,4]);ts=np.array([0,1,1,31,40,40,200]);ends=np.array([1,0,1,0,1,1,0],bool)
    z=extras(x,ts,ends)
    for stop in range(1,8):np.testing.assert_allclose(z[:stop],extras(x[:stop],ts[:stop],ends[:stop]),atol=1e-7)
    np.testing.assert_allclose(np.expm1(z[2,3]),9,rtol=1e-6)
    np.testing.assert_allclose(np.expm1(z[2,7]),2,rtol=1e-6)
    assert z[-1,3]==0 and z[-1,4]==.5 and z[-1,-1]==0
    np.testing.assert_allclose(z[2,0],np.log(1.5),rtol=1e-6)
    print('Rolling-feature prefix, tied-timestamp, transaction-count, and quiet-window checks passed',flush=True)

def prepare():
    import torch
    from alpha.gru.search_data import load_cache
    from alpha.gru.quiet import FEATURES
    from alpha.gru.local_cohort import sources
    torch.set_num_threads(2);checks();OUT.mkdir(exist_ok=False)
    data,_,provenance=load_cache(CACHE);data=data[False];assert [len(data[s]) for s in ('train','validation')]==[100,50]
    proto=dict(status='preparing',cache_sha256=sha(CACHE),source_provenance=provenance,features=list(FEATURES)+EXTRA,parameters=PARAMS,test_loaded=False,selection='Fixed 300 trees; no tuning, calibration, validation early stopping, or feature selection',weighting='Equal coin; existing 80/20 active/quiet mass',age='Seconds since graduation / 43200, retained as original channel 5',rolling='Window (t-w,t], current/past rows only; young return anchor first transaction mark; no-volume buy share .5; population std of transaction-end log-price increments; zero increments included; quiet ticks are not transactions')
    write('protocol.json',proto);write('status.json',dict(status='preparing',pid=os.getpid()))
    total=time.monotonic();metadata={};files=[]
    for split,coins in data.items():
        local={source.coin['mint']:(source,row) for source,row in sources(ROOT/'alpha/generated/emerald_cohort_200_local',split)}
        matrices=[];ys=[];ws=[];ks=[];ids=[];metadata[split]=[]
        for i,c in enumerate(coins):
            x=c.x.numpy();ts=np.rint(x[:,5].astype(float)*43200).astype(np.int64);ends=c.kinds.numpy()==0
            # Cache omits origin kind for zero-output final sells. Decode only affected coins
            # to recover exact transaction boundaries, including those ungraded transactions.
            if int(ends.sum())!=c.audit['transactions']:
                source,row=local[c.mint];assert sha(ROOT/'alpha/generated/emerald_cohort_200_local'/row['file'])==row['sha256']
                real=np.flatnonzero(x[:,9]==1);offset=0;ends=np.zeros(len(x),bool)
                for swaps in source.transactions():
                    offset+=len(swaps);ends[real[offset-1]]=True
                assert offset==len(real)
            assert int(ends.sum())==c.audit['transactions']
            z=extras(x,ts,ends);good=c.y.numpy()!=-100;assert np.all(c.w.numpy()[~good]==0)
            matrices.append(np.concatenate((x[good],z[good]),1));ys.append(c.y.numpy()[good]);ws.append(c.w.numpy()[good]);ks.append(c.kinds.numpy()[good]);ids.append(np.full(good.sum(),i,np.int32))
            metadata[split].append(dict(mint=c.mint,start=c.start,end=c.end,rows=int(good.sum()),active=int(((c.kinds.numpy()==0)&good).sum()),quiet=int(((c.kinds.numpy()==1)&good).sum()),transactions=int(ends.sum())))
            if (i+1)%10==0:print(f'{split}: prepared {i+1}/{len(coins)} coins',flush=True)
        path=OUT/f'{split}.npz';np.savez(path,x=np.concatenate(matrices),y=np.concatenate(ys),w=np.concatenate(ws).astype(float),k=np.concatenate(ks),ids=np.concatenate(ids));files.append(path)
    write('coins.json',metadata);write('inputs.json',dict(seconds=time.monotonic()-total,files={p.name:sha(p) for p in files}));write('status.json',dict(status='prepared',pid=os.getpid()));print('Preparation complete',flush=True)

def metrics(y,p,k,ids,w):
    result={};per=[]
    for i in np.unique(ids):
        row={}
        for kind,name in ((0,'active'),(1,'quiet')):
            m=(ids==i)&(k==kind);truth=y[m];prob=p[m]
            if len(truth):
                cm=np.bincount(truth*5+prob.argmax(1),minlength=25).reshape(5,5)
                row[name]=dict(n=len(truth),cross_entropy=float(-np.log(np.clip(prob[np.arange(len(truth)),truth],1e-15,1)).mean()),brier=float(((prob-np.eye(5)[truth])**2).sum(1).mean()),accuracy=float(np.trace(cm)/len(truth)),confusion=cm.tolist())
        per.append(row)
    for name in ('active','quiet'):
        rows=[r[name] for r in per if name in r];cm=sum(np.array(r['confusion'])/r['n'] for r in rows)/len(rows)
        actual=cm.sum(1);predicted=cm.sum(0);tp=cm.diagonal();precision=np.divide(tp,predicted,out=np.zeros(5),where=predicted>0);recall=np.divide(tp,actual,out=np.zeros(5),where=actual>0);f1=np.divide(2*precision*recall,precision+recall,out=np.zeros(5),where=precision+recall>0)
        result[name]=dict(coins=len(rows),**{m:float(np.mean([r[m] for r in rows])) for m in ('cross_entropy','brier','accuracy')},macro_f1=float(f1.mean()),balanced_accuracy=float(recall.mean()),precision=precision.tolist(),recall=recall.tolist(),f1=f1.tolist(),actual_share=actual.tolist(),predicted_share=predicted.tolist(),confusion_equal_coin=cm.tolist())
    result['weighted']=dict(cross_entropy=float(np.dot(w,-np.log(np.clip(p[np.arange(len(y)),y],1e-15,1)))/w.sum()),brier=float(np.dot(w,((p-np.eye(5)[y])**2).sum(1))/w.sum()),accuracy=float(np.dot(w,p.argmax(1)==y)/w.sum()))
    return result,per

def fit():
    import lightgbm as lgb
    checks();protocol=json.loads((OUT/'protocol.json').read_text());checksums=json.loads((OUT/'inputs.json').read_text())['files']
    for n,d in checksums.items():assert sha(OUT/n)==d
    data={s:dict(np.load(OUT/f'{s}.npz')) for s in ('train','validation')};tr=data['train'];write('status.json',dict(status='fitting',pid=os.getpid()))
    # Normalize total mass to row count so min_child_samples/Hessian regularization
    # remain meaningful. Relative equal-coin and active/quiet weights stay unchanged.
    sample_weight=tr['w']*(len(tr['y'])/tr['w'].sum());model=lgb.LGBMClassifier(**PARAMS);start=time.monotonic()
    model.fit(tr['x'],tr['y'],sample_weight=sample_weight,feature_name=protocol['features']);seconds=time.monotonic()-start
    model.booster_.save_model(str(OUT/'model.txt'));reloaded=lgb.Booster(model_file=str(OUT/'model.txt'))
    priors=[]
    for kind in (0,1):
        ps=[]
        for i in np.unique(tr['ids']):
            m=(tr['ids']==i)&(tr['k']==kind)
            if m.any():ps.append(np.bincount(tr['y'][m],minlength=5)/m.sum())
        p=np.mean(ps,axis=0);priors.append(p/p.sum())
    results=dict(configuration=PARAMS,features=protocol['features'],training_seconds=seconds,lightgbm_version=lgb.__version__,baseline_priors=np.array(priors).tolist(),selection='fixed 300 trees',test_loaded=False)
    for s,d in data.items():
        p=model.predict_proba(d['x']);np.testing.assert_allclose(p,reloaded.predict(d['x']),atol=1e-12)
        measured,per=metrics(d['y'],p,d['k'],d['ids'],d['w']);baseline,_=metrics(d['y'],np.array(priors)[d['k']],d['k'],d['ids'],d['w']);results[s]=dict(model=measured,baseline=baseline);write(f'{s}_per_coin.json',per)
        print(s,json.dumps(measured['active']),flush=True)
    write('result.json',results);write('feature_importance.json',[dict(name=n,gain=float(g),splits=int(v)) for n,g,v in zip(protocol['features'],model.booster_.feature_importance('gain'),model.booster_.feature_importance('split'))]);write('status.json',dict(status='complete',training_seconds=seconds,model_sha256=sha(OUT/'model.txt'),reload_verified=True));print('Fit complete',seconds,flush=True)
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('phase',choices=['prepare','fit','checks']);args=parser.parse_args();globals()[args.phase]()
