"""Local-only label audits and three isolated Alpha learning comparisons."""
import os
for _k in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','VECLIB_MAXIMUM_THREADS','NUMEXPR_NUM_THREADS'):
    os.environ[_k]='1'
import argparse
from bisect import bisect_right
from collections import deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
import copy
import json
import math
import multiprocessing as mp
from pathlib import Path
import random
import time
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F
from .quiet import Coin, Forecast, evaluate
from .class_weight_trial import classification, sha
from .search import Config, SearchGRU, load_model
from .search_data import load_cache, atomic_save
from .local_cohort import sources
from .run_trial import daily_rate
from .run_quiet import write

ROOT=Path(__file__).resolve().parents[2]
SEARCH=ROOT/'alpha/generated/search_20260930_v1'
OUT=ROOT/'alpha/generated/triage_20261001_v1'

def setup():
    torch.set_num_threads(1)
    if torch.get_num_interop_threads()!=1: torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)

def brief(model, coins):
    r=evaluate(model,coins)
    return dict(metrics=r['coin_mean'],classification=classification(r))

def ages(c):
    return np.rint(c.x[:,5].double().numpy()*43200).astype(np.int64)

def recut(c, seconds=300, cap=10240):
    """Merge existing complete chunks; never introduce a transaction split."""
    ts=ages(c); result=[]; a=None; block=None
    for lo,hi in c.cuts:
        b=int(ts[lo])//seconds
        if a is not None and (b!=block or hi-a>cap):
            result.append((a,lo)); a=None
        if a is None: a=lo; block=b
    if a is not None: result.append((a,len(c.y)))
    return replace(c,cuts=result)

def recent(c, window=120):
    """Prior/current observations only. Window is (t-120,t], price anchor <=t-120."""
    ts=ages(c); x=c.x.double().numpy(); q=np.expm1(x[:,1])
    prefix=np.r_[0.,np.cumsum(q)]; buys=np.r_[0.,np.cumsum(q*x[:,0])]
    left=np.searchsorted(ts,ts-window,side='right')
    # The current row ends the prefix, so later same-second swaps never leak in.
    total=prefix[np.arange(len(ts))+1]-prefix[left]
    buy=buys[np.arange(len(ts))+1]-buys[left]
    total=np.maximum(total,0.); buy=np.clip(buy,0.,total)
    share=np.divide(buy,total,out=np.full(len(ts),.5),where=total>1e-8)
    anchor=np.maximum(np.minimum(left-1,np.arange(len(ts))),0)
    momentum=x[:,7]-x[anchor,7]
    extra=np.stack((np.log1p(total),share,momentum),axis=1)
    if not np.isfinite(extra).all(): raise ValueError('Invalid recent inputs')
    return torch.tensor(extra,dtype=torch.float32)

def add_recent(data):
    extras={s:[recent(c) for c in cs] for s,cs in data.items()}
    mean=torch.zeros(3,dtype=torch.float64)
    for c,z in zip(data['train'],extras['train']): mean+=(z.double()*c.w.double()[:,None]).sum(0)/len(data['train'])
    var=torch.zeros(3,dtype=torch.float64)
    for c,z in zip(data['train'],extras['train']): var+=((z.double()-mean).square()*c.w.double()[:,None]).sum(0)/len(data['train'])
    scale=var.sqrt().clamp_min(1e-6)
    result={s:[replace(c,x=torch.cat((c.x,((z.double()-mean)/scale).float()),1)) for c,z in zip(cs,extras[s])] for s,cs in data.items()}
    return result,dict(mean=mean.tolist(),scale=scale.tolist(),window_seconds=120,zero_volume_buy_share=.5,
                       names=['recent_volume_usd_log1p','recent_buy_volume_share','recent_log_price_change'],fit_split='train')

def cache_audit(c):
    ts=ages(c); logp=c.x[:,7].double().numpy(); valid=c.y.numpy()!=-100
    trade=c.x[:,9].numpy()==1
    # A held zero-output event need not enter this tape: its price is unchanged.
    tape=np.flatnonzero(trade)
    j=np.searchsorted(ts[tape],ts+300,side='right')-1
    endpoint=logp[tape[np.maximum(j,0)]]
    boundary=np.log1p(np.array([-.2,-.05,.05,.2]))
    delta=endpoint-logp; y=np.searchsorted(boundary,delta,side='right')
    near=np.min(abs(delta[:,None]-boundary),axis=1)<3e-6
    mismatch=valid&(y!=c.y.numpy())
    if (mismatch&~near).any(): raise ValueError(f'Cached target mismatch: {c.mint}')
    if np.any(valid&(ts+300>=c.end-c.start)): raise ValueError('Coverage mask mismatch')
    if np.any(np.diff(ts)<0) or not torch.isfinite(c.x).all(): raise ValueError('Invalid cached inputs')
    mass=[float(c.w[c.kinds==k].sum()) for k in (0,1)]
    # Compare maximum recorded future price with endpoint using a monotone deque.
    origins=np.flatnonzero(valid&(c.kinds.numpy()==0)); future=[]; queue=deque(); right=0
    for i in origins:
        while right<len(tape) and ts[tape[right]]<=ts[i]+300:
            idx=tape[right]
            while queue and logp[queue[-1]]<=logp[idx]: queue.pop()
            queue.append(idx); right+=1
        while queue and queue[0]<i: queue.popleft()
        future.append(logp[queue[0]]-logp[i] if queue else 0.)
    peak=np.asarray(future); opportunities=peak>=math.log1p(.2)
    return dict(mint=c.mint,rows=len(c.y),labels=int(valid.sum()),near_boundary=int((valid&near).sum()),
                float_boundary_mismatches=int(mismatch.sum()),mass=mass,
                active_origins=len(origins),recorded_peak_ge20=int(opportunities.sum()),
                peak_ge20_but_endpoint_below20=int((opportunities&(c.y.numpy()[origins]!=4)).sum()),
                peak_ge20_share=float(opportunities.mean()) if len(origins) else None,
                peak_ge20_endpoint_below20_share=float((opportunities&(c.y.numpy()[origins]!=4)).mean()) if len(origins) else None)

def raw_reference(source,fx):
    """Independent tracked-feature and linear deadline-label calculation; shared decoder."""
    rows=[]; times=[]; kinds=[]; prices=[]; marks=[]; last_t=last_price_t=last_p=first=high=None; volume=0.; tick=None
    last_reserve=None; zero=0
    def append_quiet(t):
        rows.append([0.,0.,0.,math.log1p(t-last_t),math.log1p(last_reserve*fx),(t-source.graduation)/43200,
                     math.log1p(volume),math.log(last_p/first),last_p/high-1,0.,math.log1p(t-last_price_t)])
        times.append(t); kinds.append(1); prices.append(last_p)
    for swaps in source.transactions():
        t=swaps[0].timestamp
        while tick is not None and tick<t:
            append_quiet(tick); tick+=60
        for index,s in enumerate(swaps):
            iszero=not s.buy and s.token_amount>0 and s.quote_amount==0
            p=last_p if iszero else s.quote_amount/s.token_amount
            if first is None: first=p
            high=max(high or p,p); volume+=s.quote_amount*fx
            rows.append([float(s.buy),math.log1p(s.quote_amount*fx),math.log(p/last_p) if last_p is not None else 0.,
                         math.log1p(t-last_t) if last_t is not None else 0.,math.log1p(s.quote_reserve_after*fx),
                         (t-source.graduation)/43200,math.log1p(volume),math.log(p/first),p/high-1,1.,
                         math.log1p(t-last_price_t) if iszero else 0.])
            times.append(t); kinds.append(0 if index==len(swaps)-1 and not iszero else -1); prices.append(p)
            last_t=t; last_reserve=s.quote_reserve_after
            if not iszero: last_p=p; last_price_t=t
            else: zero+=1
        marks.append((t,last_p)); tick=t+60
    while tick is not None and tick<source.coverage_end:
        append_quiet(tick); tick+=60
    mt=[t for t,p in marks]; mp_=[p for t,p in marks]
    y=[]
    for t,origin,k in zip(times,prices,kinds):
        if k<0 or t+300>=source.coverage_end: y.append(-100); continue
        ratio=mp_[bisect_right(mt,t+300)-1]/origin
        y.append(sum(ratio>=b for b in (.8,.95,1.05,1.2)))
    return torch.tensor(rows,dtype=torch.float32),torch.tensor(y),torch.tensor(kinds),zero

class DiagnosticGRU(nn.Module):
    def __init__(self,inputs=11,hidden=32):
        super().__init__(); self.body=nn.GRU(inputs,hidden,batch_first=True); self.head=nn.Linear(hidden,5)
    def forward(self,x,hidden=None):
        z,hidden=self.body(x,hidden); return self.head(z)[0],hidden

def train_one(model,opt,c):
    model.train(); opt.zero_grad(set_to_none=True); h=None
    for x,y,k,w in c.batches():
        z,h=model(x,h)
        if (w>0).any():
            loss=(F.cross_entropy(z,y,ignore_index=-100,reduction='none')*w).sum()
            if not torch.isfinite(loss): raise ValueError('Nonfinite loss')
            loss.backward()
        h=h.detach()
    norm=float(nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)); opt.step()
    return norm

def fit(name,out,verify=False):
    setup(); out=Path(out); out.mkdir(exist_ok=False)
    data=load_cache(SEARCH/'inputs.pt')[0][False]
    extra=None
    if name=='memory300': data={s:[recut(c) for c in cs] for s,cs in data.items()}
    if name=='recent120': data,extra=add_recent(data)
    torch.manual_seed(7); model=DiagnosticGRU(14 if name=='recent120' else 11,128 if name=='capacity128' else 32)
    opt=torch.optim.Adam(model.parameters(),lr=.001); rng=random.Random(7)
    best=significant=-1.; bad=0; history=[]
    for epoch in range(1,41):
        started=time.monotonic(); order=list(data['train']); rng.shuffle(order); norms=[]
        for i,c in enumerate(order,1):
            write(out/'status.json',dict(status='running',pid=os.getpid(),epoch=epoch,coin=i,name=name))
            norms.append(train_one(model,opt,c))
        train=brief(model,data['train']); val=brief(model,data['validation']); score=val['classification']['active']['macro_f1']
        entry=dict(epoch=epoch,seconds=time.monotonic()-started,train=train,validation=val,
                   gradients=dict(mean_norm=float(np.mean(norms)),max_norm=max(norms),clipped_coins=sum(n>1 for n in norms)))
        history.append(entry); write(out/'history.json',history)
        if verify:
            ref=json.loads((SEARCH/'trials/h32_l1_lr0.001_std0_s7/history.json').read_text())[0]
            if val['classification']!=ref['classification'] or val['metrics']!=ref['validation']['coin_mean']:
                raise ValueError('First-epoch control did not reproduce exactly')
            write(out/'verification.json',dict(first_epoch_exact=True,train=train,validation=val)); return dict(first_epoch_exact=True)
        if score>best:
            best=score; saved=dict(schema='alpha-diagnostic-triage-v1',name=name,inputs=model.body.input_size,hidden=model.body.hidden_size,
                                   epoch=epoch,weights=copy.deepcopy(model.state_dict()),extra_scaler=extra,train=train,validation=val)
            atomic_save(saved,out/'best.pt')
        if score>significant+.001: significant=score; bad=0
        else: bad+=1
        atomic_save(dict(epoch=epoch,weights=model.state_dict(),optimizer=opt.state_dict(),shuffle_rng=rng.getstate()),out/'latest.pt')
        write(out/'status.json',dict(status='running',pid=os.getpid(),epoch=epoch,name=name,best=best,epoch_seconds=entry['seconds']))
        print(f'{name} epoch {epoch}: train F1 {train["classification"]["active"]["macro_f1"]:.4f}, val {score:.4f}, {entry["seconds"]:.1f}s',flush=True)
        if bad>=8: break
    model.load_state_dict(saved['weights'])
    reloaded=torch.load(out/'best.pt',map_location='cpu',weights_only=True)
    check=DiagnosticGRU(reloaded['inputs'],reloaded['hidden']); check.load_state_dict(reloaded['weights'])
    for key,v in model.state_dict().items(): assert torch.equal(v,check.state_dict()[key])
    result=dict(name=name,epochs=epoch,best_epoch=saved['epoch'],train=saved['train'],validation=saved['validation'],
                parameters=sum(p.numel() for p in model.parameters()),checkpoint_sha256=sha(out/'best.pt'),reload_verified=True)
    write(out/'result.json',result); write(out/'status.json',dict(status='complete',**result)); return result

def audit(out):
    setup(); out=Path(out); out.mkdir(exist_ok=False)
    cache_sha=sha(SEARCH/'inputs.pt'); control_path=SEARCH/'trials/h32_l1_lr0.001_std0_s7/best.pt'
    control_ref=json.loads((control_path.parent/'result.json').read_text())
    assert cache_sha==control_ref['identity']['cache_sha256']; assert sha(control_path)==control_ref['checkpoint_sha256']
    variants,_,_=load_cache(SEARCH/'inputs.pt'); data=variants[False]
    write(out/'protocol.json',dict(document='docs/alpha/gru/TRIAGE_2026-09-30.md',cache_sha256=cache_sha,
          code_sha256=sha(Path(__file__)),test_loaded=False,seed=7,max_epochs=40,optimizer_updates='one per coin',
          treatments=['memory300','capacity128','recent120'],maximum_workers=2,control_checkpoint_sha256=sha(control_path)))
    checks={s:[cache_audit(c) for c in cs] for s,cs in data.items()}; write(out/'cache_audit.json',checks)
    train=data['train']; selected=list(dict.fromkeys([c.mint for c in train[:3]]+
        [max(train,key=lambda c:len(c.y)).mint,max(train,key=lambda c:c.audit['quiet_updates']).mint,
         next(c.mint for c in train if ((c.x[:,9]==1)&(c.x[:,1]==0)).any())]))
    # Fill to six without outcome-based selection.
    for c in train:
        if len(selected)>=6: break
        if c.mint not in selected: selected.append(c.mint)
    local=ROOT/'alpha/generated/emerald_cohort_200_local'; manifest=json.loads((local/'manifest.json').read_text())
    day=manifest['splits']['train']['day']; fx,_=daily_rate(local/f'fx_{day}.json',day); raw=[]
    for source,row in sources(local,'train'):
        if source.coin['mint'] not in selected: continue
        assert sha(local/row['file'])==row['sha256']; c=next(c for c in train if c.mint==source.coin['mint'])
        x,y,k,zero=raw_reference(source,fx)
        torch.testing.assert_close(x,c.x,rtol=2e-6,atol=2e-6)
        assert torch.equal(y,c.y) and torch.equal(k,c.kinds)
        raw.append(dict(mint=c.mint,rows=len(y),zero_output_sells=zero,features_match=True,labels_match=True))
        write(out/'raw_audit.json',raw); print('Raw reference verified',c.mint,len(y),flush=True)
    assert len(raw)==6
    # Frozen evaluation should not depend materially on gradient chunking.
    control,_=load_model(control_path); standard=brief(control,data['validation'])
    assert standard['classification']==control_ref['classification']
    merged=brief(control,[recut(c) for c in data['validation']])
    delta=abs(merged['classification']['active']['macro_f1']-standard['classification']['active']['macro_f1'])
    if delta>1e-5: raise ValueError('Partition changed frozen classification')
    refs={'search32_control':{'train':brief(control,train),'validation':standard}}
    for name,path in [('ordinary32',ROOT/'alpha/generated/quiet_20260929_v1/gru/best.pt'),
                      ('class_weighted32',ROOT/'alpha/generated/class_weighted_20260930_v1/weighted_gru/best.pt')]:
        before=sha(path); saved=torch.load(path,map_location='cpu',weights_only=True)
        model=Forecast('gru'); model.load_state_dict(saved['weights'])
        refs[name]={'checkpoint_sha256':before,'train':brief(model,train),'validation':brief(model,data['validation'])}
        assert sha(path)==before
    write(out/'references.json',refs)
    write(out/'audit_status.json',dict(status='passed',raw_coins=6,cache_coins=150,test_loaded=False,
          frozen_partition_f1_difference=delta,cache_sha256=cache_sha))
    print('Audits passed; frozen references saved',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--execute',action='store_true')
    p.add_argument('--phase',choices=['audit','verify','fit'],required=True); args=p.parse_args()
    if not args.execute: p.error('--execute required')
    if args.phase=='audit': audit(OUT); return
    if json.loads((OUT/'audit_status.json').read_text())['status']!='passed': raise ValueError('Audit prerequisite')
    if args.phase=='verify': fit('control_first_epoch',OUT/'control_first_epoch',verify=True); return
    if not json.loads((OUT/'control_first_epoch/verification.json').read_text())['first_epoch_exact']: raise ValueError('Verification prerequisite')
    results={}
    with ProcessPoolExecutor(max_workers=2,mp_context=mp.get_context('spawn')) as pool:
        jobs={pool.submit(fit,n,OUT/n):n for n in ('memory300','capacity128','recent120')}
        for future in as_completed(jobs):
            n=jobs[future]; results[n]=future.result(); write(OUT/'treatments.json',results)
    expected=json.loads((OUT/'protocol.json').read_text())['cache_sha256']; assert sha(SEARCH/'inputs.pt')==expected
    write(OUT/'status.json',dict(status='complete',treatments=list(results),test_loaded=False,original_cache_unchanged=True))

if __name__=='__main__': main()
