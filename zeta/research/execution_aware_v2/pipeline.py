"""Resumable archive preparation; all output stays in the new Zeta directory."""
import os
for _key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[_key] = '2'
import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import shutil
import time
import traceback
import numpy as np
from .pool import Pool, buy, sell, overlay, validate_event
from .protocol import TIMINGS, buy_can_fill, net_return

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT/'zeta/generated/zeta_v2_setup'
SOURCE = ROOT/'zeta/generated/zeta_scale_20261003_v1'


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n')
    tmp.replace(path)


def pulse(stage, **kw):
    value = dict(stage=stage, at=time.time(), pid=os.getpid(), **kw)
    write(OUT/'status.json', value)
    print(json.dumps(value), flush=True)


def freeze():
    from zeta.research.scale import rows_for
    path = OUT/'experiment.json'
    if path.exists():
        return read(path)
    p = read(SOURCE/'protocol.json')
    winner = read(ROOT/'zeta/generated/zeta_tune_20261004_v1/WINNER.json')['winner']
    cohorts = {s: rows_for(s, 5000 if s=='train' else None) for s in ('train','selection','evaluation')}
    for a, b in (('train','selection'),('selection','evaluation')):
        assert max(r['end'] for r in cohorts[a]) < min(r['start'] for r in cohorts[b])
    result = dict(at=time.time(), cohorts=cohorts, parameters=dict(p['parameters'], **winner['parameters']),
                  rounds=550, tuning=False, folds=False, features=p['features'],
                  stop_losses=[-.10,-.05], ticket_usd=1, scenarios=[dict(name=t.name,buy=t.buy_seconds,sell=t.sell_seconds,feed=0) for t in TIMINGS],
                  feed_assumption='Explicit zero additional feed delay scenario, NOT a measured fact; whole-second ambiguity remains',
                  state_assumption='After all known ordered transactions at or before modeled arrival; same-second origins retain chain order',
                  impact_assumption='Single hypothetical lot added to historical physical reserves; historical flows do not react; portfolio replay needs shared overlays',
                  fee_assumption='Most recently observed effective fee rates; unobserved between-event fee tier changes are not reconstructible',
                  exposure='All three reused cohorts previously exposed; not an untouched test',
                  source_hashes={str(q.relative_to(ROOT)):sha(q) for q in (SOURCE/'protocol.json', SOURCE/'cohort.json', ROOT/'zeta/generated/zeta_tune_20261004_v1/WINNER.json')})
    write(path,result)
    return result


def archive_indices(day, policy, helper, cache):
    """Read old indexes; never invoke old preparation's index-writing fallback."""
    if policy in cache:
        return cache[policy]
    from datetime import date
    manifest=helper.validate_existing(helper.ARCHIVE,policy,date.fromisoformat(day),deep=False)
    folder=helper.ARCHIVE/'raw_day_shards'/policy/day
    shard=folder/manifest['shard']['file'];st=shard.stat()
    candidates=(SOURCE/'indexes'/f'{policy}.json',ROOT/'alpha/generated/multiday_lightgbm_20261001_v1/indexes'/f'{policy}.json',OUT/'indexes'/f'{policy}.json')
    index=None
    for path in candidates:
        if path.exists():
            index=read(path)
            if index['bytes']!=st.st_size or index['mtime_ns']!=st.st_mtime_ns or index['manifest_sha256']!=sha(folder/'archive.manifest.json'):
                raise ValueError('Archive index identity mismatch')
            break
    if index is None:
        pulse('indexing',day=day,policy=policy)
        locations={};offset=0;count=0
        with shard.open('rb') as f:
            while offset<st.st_size:
                f.seek(offset);prefix=f.read(helper.PREFIX.size)
                magic, hs, ps=helper.PREFIX.unpack(prefix)
                if magic!=helper.MAGIC or hs>1000000 or ps>512*1024**2:
                    raise ValueError('Invalid archive header')
                header=json.loads(f.read(hs));locations.setdefault(str(header['window_id']),[]).append([header['page_ordinal'],offset])
                offset+=helper.PREFIX.size+hs+ps+helper.DIGEST_BYTES;count+=1
                if count%1000==0:pulse('indexing',day=day,policy=policy,records=count,offset=offset,bytes=st.st_size)
        if offset!=st.st_size or count!=manifest['records']:raise ValueError('Archive index incomplete')
        index=dict(bytes=st.st_size,mtime_ns=st.st_mtime_ns,manifest_sha256=sha(folder/'archive.manifest.json'),locations=locations)
        write(OUT/'indexes'/f'{policy}.json',index)
    cache[policy]=(shard,index)
    return shard,index


def decode(source):
    from core.readers.corpus import helpers
    from core.readers.transactions import ordered_transactions
    from core.decoding.records import Swap
    helper=helpers();coin=source.coin
    txs=[];market_state=[];states=[];times=[];prices=[];audit=Counter();p=None;virtual=None
    for tx in ordered_transactions(source.pages()):
        if tx['meta'].get('err') is not None:continue
        events=[e for e in helper.transaction_events(tx) if e.get('pool')==coin['pool']]
        decoded=helper.events(tx,coin,audit)
        balances=tx['meta'].get('postTokenBalances',[])
        bb=[b for b in balances if b.get('owner')==coin['pool'] and b['mint']==coin['mint']]
        qb=[b for b in balances if b.get('owner')==coin['pool'] and b['mint']==helper.WSOL_MINT]
        bad=False
        for e in events:
            if 'virtual_quote_reserves' in e:virtual=int(e['virtual_quote_reserves'])
            if e['event'] in ('BuyEvent','SellEvent'):
                try:
                    p=validate_event(e);audit['integer_swap_verified']+=1
                except ValueError as error:
                    audit[str(error)]+=1;bad=True;p=None
        if len(bb)==1 and len(qb)==1 and p is not None and virtual is not None and not bad:
            p=replace(p,base=int(bb[0]['uiTokenAmount']['amount']),quote=int(qb[0]['uiTokenAmount']['amount']),virtual=virtual)
            audit['post_balances_available']+=1
        elif events or bb or qb:
            p=None;audit['unknown_pool_state']+=1
        states.append(p);times.append(tx['blockTime']-source.graduation)
        if not decoded:continue
        scales={b['uiTokenAmount']['decimals'] for key in ('preTokenBalances','postTokenBalances') for b in tx['meta'].get(key,[]) if b['mint']==coin['mint']}
        if len(scales)!=1:raise ValueError('Missing base decimals')
        scale=10**next(iter(scales));swaps=[]
        for ei,buy_flag,q,price,reserve in decoded:
            e=events[ei];rawq=int(e['quote_amount_in_with_lp_fee']-e['lp_fee']) if buy_flag else int(e['quote_amount_out'])
            tokens=int(e['base_amount_out'] if buy_flag else e['base_amount_in'])
            swaps.append(Swap(helper.transaction_signature(tx),tx['slot'],tx['transactionIndex'],ei,tx['blockTime'],bool(buy_flag),q,tokens/scale,reserve,rawq))
        txs.append(swaps);market_state.append(len(states)-1)
        prices.append(rawq/tokens if rawq>0 and tokens>0 else (prices[-1] if prices else np.nan))
    if not txs:raise ValueError('No market transactions')
    return txs,np.array(market_state),states,np.array(times),np.array(prices),audit


def features(txs, source, fx, cache):
    """Rebuild original causal 24 channels and locate preserved cache origins."""
    from core.ml.quiet_features import prepare
    from core.ml.window_features import extras
    from core.ml.window_features import context
    c=prepare(lambda:iter(txs),source.coin['mint'],source.graduation,source.coverage_end,fx)
    x=c.x.numpy();t=np.rint(x[:,5].astype(float)*43200).astype(int)
    n=len(x);ii=np.arange(n);real=np.flatnonzero(x[:,9]==1);ends=np.zeros(n,bool);size=np.zeros(n);net=np.zeros(n);begin=np.arange(n);market=np.full(n,-1,int);offset=0
    for j,tx in enumerate(txs):
        ix=real[offset:offset+len(tx)];end=ix[-1];ends[end]=True;begin[end]=ix[0]
        q=np.array([v.quote_amount*fx for v in tx]);b=np.array([v.buy for v in tx]);size[end]=q.sum();net[end]=q[b].sum()-q[~b].sum();market[end]=j;offset+=len(tx)
    assert offset==len(real)
    full=np.column_stack([x,extras(x,t,ends),context(x,t,ends,size,begin)])
    z=full[:,:25].astype(float).copy();z[:,0]=np.sign(net)*np.log1p(np.abs(net));prev=np.r_[-1,np.maximum.accumulate(np.where(ends,ii,-1))[:-1]];before=np.maximum(begin-1,0)
    z[ends,2]=x[ends,7]-x[before[ends],7];z[ends&(prev<0),2]=0;z[ends,3]=np.log1p(np.where(prev>=0,t-t[np.maximum(prev,0)],0)[ends]);z=z[:,[j for j in range(25) if j!=1]].astype(np.float32)
    kinds=c.kinds.numpy();lookup=defaultdict(list)
    for i in np.flatnonzero(kinds>=0):lookup[(int(t[i]),int(kinds[i]))].append(i)
    positions=[];last=-1
    for row,age,kind in zip(cache['x'],cache['age'],cache['k']):
        candidates=[i for i in lookup[(int(age),int(kind))] if i>last and np.allclose(z[i],row,rtol=2e-6,atol=2e-6,equal_nan=True)]
        if len(candidates)!=1:raise ValueError('Decision-time feature/cache origin parity failed')
        last=candidates[0];positions.append(last)
    return market[np.array(positions)], dict(feature_rows_verified=len(positions),feature_count=24)


def labels(age, origin_market, market_states, states, times, market_prices, budget, scenario, stop, end):
    n=len(age);outcome=np.full(n,-100,np.int8);status=np.full(n,3,np.int8)
    # status: 0 filled/closed, 1 failed slippage, 2 nonfillable, 3 unknown/incomplete.
    result=np.full(n,np.nan);trigger_ret=np.full(n,np.nan);entry=np.full(n,np.nan);exit_at=np.full(n,np.nan);token=np.zeros(n,np.int64);cost=np.zeros(n,np.int64);proceeds=np.zeros(n,np.int64);observed=np.zeros(n,np.int32)
    mt=times[market_states]
    for i,a in enumerate(age):
        decision_state=int(market_states[origin_market[i]]) if origin_market[i]>=0 else int(np.searchsorted(times,a,side='right')-1)
        if decision_state<0 or states[decision_state] is None:continue
        arrival=float(a)+scenario['buy'];bi=int(np.searchsorted(times,arrival,side='right')-1)
        if bi<0 or states[bi] is None or arrival+300+scenario['sell']>=end:continue
        try:quoted,_,_=buy(states[decision_state],budget);tokens,spent,deposit=buy(states[bi],budget)
        except ValueError:status[i]=2;continue
        if not buy_can_fill(tokens,quoted):status[i]=1;result[i]=-10000/budget;continue
        token[i]=tokens;cost[i]=spent;entry[i]=arrival;observed[i]=int(bi-decision_state)
        anchor=spent/tokens
        lo=int(np.searchsorted(mt,arrival,side='right'));hi=int(np.searchsorted(mt,arrival+300,side='right'))
        returns=market_prices[lo:hi]/anchor-1
        hits=np.flatnonzero((returns>=.20)|(returns<=stop))
        if len(hits):
            j=lo+int(hits[0]);trigger=float(mt[j]);outcome[i]=1 if market_prices[j]/anchor-1>=.20 else -1;trigger_ret[i]=market_prices[j]/anchor-1
        else:trigger=arrival+300;outcome[i]=0
        arrival_exit=trigger+scenario['sell'];si=int(np.searchsorted(times,arrival_exit,side='right')-1)
        if si<0 or states[si] is None:outcome[i]=-100;continue
        try:
            filled,_=sell(overlay(states[si],tokens,deposit),tokens)
        except ValueError:outcome[i]=-100;status[i]=2;continue
        status[i]=0;proceeds[i]=filled;exit_at[i]=arrival_exit;result[i]=net_return(spent,filled,20000)
    return dict(outcome=outcome,status=status,net_return=result,trigger_return=trigger_ret,entry_at=entry,exit_at=exit_at,tokens=token,cost=cost,proceeds=proceeds,intervening_transactions=observed)


def prepare(limit=None):
    from core.readers.coins import CoinSource
    from core.readers.corpus import helpers
    spec=freeze();proto=read(SOURCE/'protocol.json');helper=helpers();indices={};done=0
    summaries=[]
    for split,rows in spec['cohorts'].items():
        for ordinal,row in enumerate(rows):
            mint=row['mint'];dest=OUT/'coins'/f'{mint}.npz';meta=dest.with_suffix('.json')
            if meta.exists():
                info=read(meta)
                if not dest.exists() or sha(dest)!=info['sha256']:raise ValueError('New cache digest mismatch')
                summaries.append(info);done+=1;continue
            if shutil.disk_usage(ROOT).free < 10*1024**3:
                raise RuntimeError('Local preparation disk reserve below 10 GiB; checkpoint retained')
            pulse('preparing_execution_labels',split=split,completed=done,total=sum(map(len,spec['cohorts'].values())),day=row['day'],mint=mint)
            windows=next(ws for ws in proto[split][row['day']] if ws[0]['mint']==mint)
            locations={}
            for w in windows:
                path,index=archive_indices(row['day'],w['policy_version'],helper,indices)
                locations[w['id']]=[(o,path,offset) for o,offset in index['locations'][str(w['id'])]]
            source=CoinSource(row['day'],windows[0],windows,locations)
            txs,market_states,states,times,prices,audit=decode(source)
            old=SOURCE/'coins'/f'{mint}.npz'
            cache=dict(np.load(old));original=read(old.with_suffix('.json'))
            if sha(old)!=original['sha256']:raise ValueError('Original cache digest mismatch')
            fx=float(read(ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'/f"fx_{row['day']}.json")['usd_per_quote'])
            origin,parity=features(txs,source,fx,cache)
            data=dict(x=cache['x'],k=cache['k'],age=cache['age'])
            counts={};budget=round(1e9/fx)
            for scenario in spec['scenarios']:
                for variant,stop in enumerate(spec['stop_losses'],1):
                    key=f"v{variant}_{scenario['name']}"
                    arrays=labels(cache['age'],origin,market_states,states,times,prices,budget,scenario,stop,source.coverage_end-source.graduation)
                    data.update({key+'_'+k:v for k,v in arrays.items()});counts[key]=dict(Counter(map(str,arrays['status'].tolist())))
            dest.parent.mkdir(parents=True,exist_ok=True);tmp=dest.with_suffix('.tmp.npz');np.savez_compressed(tmp,**data);tmp.replace(dest)
            info=dict(mint=mint,day=row['day'],start=source.graduation,end=source.coverage_end,split=split,ordinal=ordinal,rows=len(cache['age']),fx=fx,budget_lamports=budget,audit=dict(audit),parity=parity,counts=counts,sha256=sha(dest),at=time.time())
            write(meta,info);summaries.append(info);done+=1
            write(OUT/'preparation_progress.json',dict(completed=done,total=sum(map(len,spec['cohorts'].values())),at=time.time(),last=info))
            if limit and done>=limit:
                write(OUT/'subset_audit.json',summaries);pulse('subset_prepared',completed=done);return
    write(OUT/'DATA_READY.json',dict(at=time.time(),coins=done,rows=sum(r['rows'] for r in summaries),summaries=summaries))
    pulse('execution_labels_ready',coins=done)


def supervisor():
    OUT.mkdir(parents=True,exist_ok=True)
    lock=(OUT/'supervisor.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    write(OUT/'supervisor.json',dict(pid=os.getpid(),started=time.time()))
    subprocess.run([str(ROOT/'.venv-rl/bin/python'),'-u','-m',__package__+'.pipeline','prepare'],cwd=ROOT,check=True)
    subprocess.run([str(ROOT/'.venv-ml/bin/python'),'-u','-m',__package__+'.train'],cwd=ROOT,check=True)
    pulse('models_trained_replay_validation_remaining')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=('prepare','supervisor'));p.add_argument('--limit',type=int);args=p.parse_args()
    try:
        if args.mode=='prepare':prepare(args.limit)
        else:supervisor()
    except Exception:
        pulse('error',diagnostic=traceback.format_exc());raise
