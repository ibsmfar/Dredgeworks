"""Execution-aware Genesis replay. Offline, checkpointed, original data read-only."""
import argparse
from collections import Counter
from dataclasses import asdict
import fcntl
import hashlib
import heapq
import os
from pathlib import Path
import shutil
import time
import traceback
import numpy as np
from . import pipeline
from .pipeline import ROOT, read, write, sha
from .pool import Pool, SharedPool, buy
from .cash import CashBook
from .protocol import buy_can_fill

SOURCE=ROOT/'zeta/generated/zeta_unseen_20261004_v1'
OUT=ROOT/'zeta/generated/genesis_zeta_2_barrier_20261007_v1'
DELAY_BUY=.8641496000036729
DELAY_SELL=.9009818556034459
FEE=10000


def status(stage, **kwargs):
    v=dict(at=time.time(),pid=os.getpid(),stage=stage,**kwargs)
    write(OUT/'replay_status.json',v);print(v,flush=True)


def prepare(limit=None):
    from core.readers.coins import CoinSource
    from core.readers.corpus import helpers
    from core.decoding.records import is_zero_output_sell
    rows=read(OUT/'cohort.json');proto=read(SOURCE/'protocol.json')
    pipeline.SOURCE=SOURCE;pipeline.OUT=OUT
    helper=helpers();indices={};counts=Counter()
    for i,row in enumerate(rows[:limit]):
        folder=OUT/'tapes';path=folder/f"{row['mint']}.npz";meta=path.with_suffix('.json')
        if meta.exists():
            if sha(path)!=read(meta)['sha256']:raise ValueError('Replay tape digest changed')
            counts.update(read(meta)['audit']);continue
        if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local disk reserve below 10 GiB')
        status('decoding_genesis_pool_tapes',completed=i,total=len(rows),mint=row['mint'])
        windows=next(w for w in proto['evaluation'][row['day']] if w[0]['mint']==row['mint'])
        locations={}
        for w in windows:
            shard,index=pipeline.archive_indices(row['day'],w['policy_version'],helper,indices)
            locations[w['id']]=[(n,shard,offset) for n,offset in index['locations'][str(w['id'])]]
        source=CoinSource(row['day'],windows[0],windows,locations)
        txs,market,states,times,prices,audit=pipeline.decode(source)
        digest=hashlib.sha256()
        for tx in txs:
            for swap in tx:digest.update(repr(asdict(swap)).encode())
        if digest.hexdigest()!=row['audit']['digest']:
            raise ValueError('Raw swap history differs from Genesis')
        old=SOURCE/'coins'/f"{row['mint']}.npz"
        if sha(old)!=row['sha256']:raise ValueError('Genesis features changed')
        with np.load(old) as z:
            active=z['k']==0;ages=z['age'][active]
            eligible=np.array([j for j,tx in enumerate(txs)
                if times[market[j]]<row['end']-row['start']-600 and not is_zero_output_sell(tx[-1])])
            if not np.array_equal(times[market[eligible]],ages):
                raise ValueError('Genesis active signal origins differ')
            # Raw history digest and cache digest both match preserved Genesis.
            signal_state=market[eligible]
        numeric=np.zeros((len(states),7),np.int64);valid=np.zeros(len(states),bool)
        for j,p in enumerate(states):
            if p is not None:numeric[j]=[p.base,p.quote,p.virtual,p.lp,p.protocol,p.creator,p.cashback];valid[j]=True
        fx=float(read(SOURCE/f"fx_{row['day']}.json")['usd_per_quote'])
        folder.mkdir(exist_ok=True);tmp=path.with_suffix('.tmp.npz')
        np.savez_compressed(tmp,times=times,pools=numeric,valid=valid,market=market,
            prices=prices,signal_state=signal_state,signal_age=ages)
        tmp.replace(path)
        write(meta,dict(mint=row['mint'],fx=fx,start=row['start'],end=row['end'],
            sha256=sha(path),audit=dict(audit),raw_digest_verified=True,signal_origin_verified=True))
        counts.update(audit)
    completed=len(list((OUT/'tapes').glob('*.json')))
    value=dict(at=time.time(),completed=completed,total=1000,audit=dict(counts))
    write(OUT/'TAPES_PROGRESS.json',value)
    if completed==1000:write(OUT/'TAPES_READY.json',value)
    status('genesis_tapes_prepared',completed=completed,total=1000)


def simulate(rows, scores, variant, cutoff, setup_lamports):
    """One shared cash ledger and one shared reserve overlay per coin.

    Decision-time features are fixed historical features. Our hypothetical
    orders affect fills but do not change historical marks or later features.
    """
    first=min(r['start'] for r in rows)
    firstfx=read(OUT/'tapes'/f"{min(rows,key=lambda r:r['start'])['mint']}.json")['fx']
    book=CashBook(round(100*1e9/firstfx),100000000)
    tapes=[];metadata=[];pools={};queue=[];seq=0;counts=Counter();records=[];timeline=[];created=set();setup_pending=set();offset=0
    stop=-.10 if variant==1 else -.05
    # State availability comes solely from archived successful transactions.
    def state(ci,t,origin=None):
        z=tapes[ci];j=int(origin) if origin is not None else int(np.searchsorted(z['times'],t-rows[ci]['start'],side='right')-1)
        if j<0 or not z['valid'][j]:raise ValueError('Unknown historical state')
        p=Pool(*map(int,z['pools'][j]))
        if ci not in pools:pools[ci]=SharedPool(p)
        else:pools[ci].update(p)
        return pools[ci]
    def push(t,kind,ci,payload):
        nonlocal seq
        seq+=1;heapq.heappush(queue,(float(t),kind,rows[ci]['mint'],seq,ci,payload))
    for ci,row in enumerate(rows):
        path=OUT/'tapes'/f"{row['mint']}.npz"
        metadata.append(read(path.with_suffix('.json')))
        if sha(path)!=metadata[-1]['sha256']:raise ValueError('Tape changed')
        with np.load(path) as d:tapes.append({k:d[k] for k in d.files})
        # Avoid converting an entire integer tape on each fractional-time search.
        tapes[-1]['times']=tapes[-1]['times'].astype(np.float64)
        tapes[-1]['market_times']=tapes[-1]['times'][tapes[-1]['market']]
        with np.load(SOURCE/'coins'/f"{row['mint']}.npz") as d:
            n=len(d['k']);prob=scores[offset:offset+n][d['k']==0];offset+=n
        z=tapes[-1]
        for j in np.flatnonzero(prob>=cutoff):
            push(row['start']+z['signal_age'][j],2,ci,int(j))
    if offset!=len(scores):raise ValueError('Prediction rows differ')
    status('simulating_genesis',variant=variant,signals=len(queue),setup_lamports=setup_lamports)
    attempts={};handled=0;high=book.initial;drawdown=0
    while queue:
        t,kind,_,serial,ci,payload=heapq.heappop(queue);handled+=1
        z=tapes[ci];fx=metadata[ci]['fx'] if kind==2 else None
        if kind==2:
            counts['signals']+=1;j=payload;lot_id=serial
            if t+DELAY_BUY+300+DELAY_SELL>=rows[ci]['end']:
                counts['incomplete_horizon']+=1;continue
            try:
                shared=state(ci,t,z['signal_state'][j]);budget=round(1e9/fx)
                quoted,_,_=buy(shared.state(),budget)
            except ValueError:counts['unknown_or_nonfillable_decision']+=1;continue
            setup=setup_lamports if ci not in created and ci not in setup_pending else 0
            admission=book.reserve(lot_id,budget,1000000,FEE,FEE,setup)
            if admission!='admitted':counts['skipped_'+admission]+=1;continue
            if setup:setup_pending.add(ci)
            attempt=dict(lot=lot_id,coin=ci,signal_at=t,budget=budget,fx=fx,
                quoted=quoted,setup=setup,entry_at=t+DELAY_BUY)
            attempts[lot_id]=attempt;counts['admitted']+=1
            push(t+DELAY_BUY,0,ci,lot_id)
        elif kind==0:
            lot_id=payload;a=attempts[lot_id]
            try:
                shared=state(ci,t);tokens,spent,_=buy(shared.state(),a['budget'])
            except ValueError:
                book.cancel(lot_id);counts['unresolved_entry']+=1
                records.append(dict(a,status='unknown_entry_no_submission_modeled'));setup_pending.discard(ci);continue
            if not buy_can_fill(tokens,a['quoted']):
                book.resolve_buy(lot_id,filled=False);counts['failed_buy']+=1
                records.append(dict(a,status='failed_slippage',net_lamports=-FEE,net_usd=-FEE*a['fx']/1e9));setup_pending.discard(ci);continue
            # If another lot created the account, its pending setup is released.
            actual_setup=a['setup'] if ci not in created else 0
            if ci not in created and a['setup']==0 and setup_lamports:
                # A prior account-creation attempt failed. Do not invent a free ATA.
                book.cancel(lot_id);counts['account_setup_unfunded']+=1;continue
            shared.buy(lot_id,a['budget']);book.resolve_buy(lot_id,filled=True,spent=spent,setup_paid=actual_setup)
            created.add(ci);setup_pending.discard(ci);counts['filled_buys']+=1
            a.update(tokens=tokens,spent=spent,actual_setup=actual_setup)
            anchor=spent/tokens;mt=z['market_times']
            lo=int(np.searchsorted(mt,t-rows[ci]['start'],side='right'))
            hi=int(np.searchsorted(mt,t-rows[ci]['start']+300,side='right'))
            r=z['prices'][lo:hi]/anchor-1
            hits=np.flatnonzero((r>=.2)|(r<=stop))
            if len(hits):
                h=lo+int(hits[0]);trigger=rows[ci]['start']+mt[h]
                reason='upper' if z['prices'][h]/anchor-1>=.2 else 'lower'
                a['trigger_return']=float(z['prices'][h]/anchor-1)
            else:trigger=t+300;reason='timeout'
            a.update(trigger_at=float(trigger),reason=reason,exit_at=float(trigger+DELAY_SELL))
            push(trigger+DELAY_SELL,1,ci,lot_id)
        else:
            lot_id=payload;a=attempts[lot_id]
            try:proceeds,_=state(ci,t).sell(lot_id)
            except ValueError:
                counts['unresolved_exit']+=1
                records.append(dict(a,status='unresolved_exit_inventory_retained'));continue
            book.resolve_sell(lot_id,filled=True,proceeds=proceeds,fee=FEE)
            net=proceeds-a['spent']-2*FEE;counts['closed']+=1
            records.append(dict(a,status='closed',proceeds=proceeds,net_lamports=net,
                net_usd=net*a['fx']/1e9,return_value=net/a['spent'],hold_seconds=t-a['entry_at']))
        if not book.reconcile():raise ValueError('Portfolio cash-flow reconciliation failed')
        value=book.cash+book.deposits+sum(l.cost for l in book.lots.values() if l.state=='open')
        high=max(high,value);drawdown=max(drawdown,high-value)
        timeline.append((t,book.cash,book.committed_capacity/1e6,book.realized,book.deposits,value))
        if handled%100000==0:status('simulating_genesis',variant=variant,handled=handled,remaining=len(queue),closed=counts['closed'])
    closed=[r for r in records if r['status']=='closed'];returns=np.array([r['return_value'] for r in closed])
    report=dict(variant=f'Zeta 2.{variant}',counts=dict(counts),cutoff=cutoff,
        realized_net_sol=book.realized/1e9,realized_net_usd_entry_fx=sum(r.get('net_usd',0) for r in records),
        network_fees_sol=book.fees/1e9,initial_sol=book.initial/1e9,initial_fx=firstfx,
        ending_cash_sol=book.cash/1e9,deposits_sol=book.deposits/1e9,
        unresolved_positions=sum(l.state=='open' for l in book.lots.values()),
        committed_acquisition_usd=book.committed_capacity/1e6,
        win_rate=float(np.mean(returns>0)) if len(returns) else None,
        average_winner=float(returns[returns>0].mean()) if np.any(returns>0) else None,
        average_loser=float(returns[returns<0].mean()) if np.any(returns<0) else None,
        average_hold_seconds=float(np.mean([r['hold_seconds'] for r in closed])) if closed else None,
        max_cost_book_drawdown_sol=drawdown/1e9,cash_reconciled=book.reconcile(),
        setup_lamports_per_new_coin=setup_lamports,
        interpretation='Cost-basis book drawdown, not executable liquidation equity; USD trade PnL uses each entry day FX, not current FX')
    return report,records,np.asarray(timeline)


def replay(limit=None):
    rows=read(OUT/'cohort.json')[:limit];identity=read(OUT/'scoring_protocol.json')
    if not all((OUT/'tapes'/f"{r['mint']}.json").exists() for r in rows):raise ValueError('Tapes incomplete')
    folder=OUT/('replay' if limit is None else f'smoke_{limit}');folder.mkdir(exist_ok=True)
    results={}
    n=sum(r['rows'] for r in rows)
    # Deposits are an explicit scenario, not fabricated historical account facts.
    for variant in (1,2):
        with np.load(OUT/f'zeta_2_{variant}_predictions.npz') as d:scores=d['p'][:n]
        for setup in (2039280,0):
            key=f'zeta_2_{variant}_'+('standard_ata' if setup else 'existing_accounts')
            target=folder/f'{key}.json'
            if target.exists():results[key]=read(target);continue
            report,records,timeline=simulate(rows,scores,variant,identity['models'][str(variant)]['cutoff'],setup)
            write(target,report);write(folder/f'{key}_trades.json',records)
            np.savez_compressed(folder/f'{key}_timeline.npz',timeline=timeline)
            results[key]=report
    write(folder/'results.json',results)
    import subprocess
    subprocess.run([str(ROOT/'.venv-ml/bin/python'),'-m',
        'zeta.research.execution_aware_v2.genesis_plot',str(folder)],cwd=ROOT,check=True)
    write(folder/'COMPLETE.json',dict(at=time.time(),coins=len(rows),scope='smoke' if limit else 'full_genesis',
        assumptions=['Whole-second archive times; zero extra feed delay assumption',
            'Observed mean detection-to-confirmation proxies used as arrival delays',
            '100 bps buy minimum; zero sell minimum; 10000 lamports per submission',
            'Fixed historical-flow shared reserve overlay; no response by historical traders',
            'Fixed historical decision features and transaction marks, unaffected by own orders',
            'Standard ATA deposit scenario 2039280 lamports per new coin versus preexisting accounts; other extensions/global setup unknown',
            'Unknown exits retain inventory/capacity, no fabricated liquidation or success',
            'Cross-coin same-time ties lexical; arrival events before new signals',
            'Previously exposed Genesis cohort; no fitting or cutoff changes']))
    status('genesis_replay_complete',coins=len(rows),folder=str(folder))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=('prepare','replay','all'));parser.add_argument('--limit',type=int)
    args=parser.parse_args();OUT.mkdir(exist_ok=True)
    lock=(OUT/'replay.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    write(OUT/'replay_process.json',dict(pid=os.getpid(),started=time.time(),mode=args.mode,limit=args.limit))
    try:
        if args.mode in ('prepare','all'):prepare(args.limit)
        if args.mode in ('replay','all'):replay(args.limit)
    except Exception:status('error',diagnostic=traceback.format_exc());raise


if __name__=='__main__':main()
