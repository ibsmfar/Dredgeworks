"""Freeze chronological candidates and validate the proposed 100/50/50 cohort.

No model is instantiated or trained. Stop on the first unresolved data problem.
"""
import argparse
from collections import defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo
from .archive import helpers,CoinSource
from .trial import TrialConfig,inspect
from .run_trial import write,daily_rate
from core.prices.daily import reference as _reference
from core.readers.cohorts import candidates as _candidates


def reference(day, out):
    return _reference(day, out, root=helpers().ROOT)


def candidates(day):
    return _candidates(day, root=helpers().ROOT)


SPLITS=(('train','2026-08-04',100),('validation','2026-08-08',50),('test','2026-08-09',50))


def index_policy(day,policy,out):
    s=helpers()
    m=s.validate_existing(s.ARCHIVE,policy,datetime.fromisoformat(day).date(),deep=False)
    p=s.ARCHIVE/'raw_day_shards'/policy/day/m['shard']['file']
    for folder in (out,s.HERE/'generated/multicoin_100_50_50_preflight_v1'):
        cached=folder/f'{policy}_offsets.json'
        if cached.exists():
            old=json.loads(cached.read_text())
            if old['shard']==str(p) and old['size']==p.stat().st_size and old['mtime_ns']==p.stat().st_mtime_ns:
                if folder!=out: write(out/cached.name,old)
                return {int(k):[(n,p,o) for n,o in v] for k,v in old['locations'].items()}
    size=p.stat().st_size; result=defaultdict(list)
    print(f'Indexing {day} {policy.rsplit("_",1)[-1]}: {size/1e6:.0f} MB sequential read',flush=True)
    with p.open('rb',buffering=8*1024*1024) as f:
        offset=0; next_report=500_000_000
        while offset<size:
            raw=f.read(s.PREFIX.size)
            if len(raw)!=s.PREFIX.size: raise ValueError('Truncated prefix')
            magic,hs,ps=s.PREFIX.unpack(raw)
            if magic!=s.MAGIC or hs>1_000_000 or ps>512*1024**2: raise ValueError('Invalid header')
            h=json.loads(f.read(hs))
            result[h['window_id']].append((h['page_ordinal'],p,offset))
            remaining=ps+s.DIGEST_BYTES
            while remaining:
                block=f.read(min(remaining,8*1024*1024))
                if not block: raise ValueError('Truncated payload')
                remaining-=len(block)
            offset+=s.PREFIX.size+hs+ps+s.DIGEST_BYTES
            if offset>=next_report:
                print(f'Index {offset/size:.0%}',flush=True); next_report+=500_000_000
    if offset!=size: raise ValueError('Shard size mismatch')
    # Metadata offsets only, no duplicated raw records. Persist to avoid rescans.
    write(out/f'{policy}_offsets.json',dict(shard=str(p),size=size,mtime_ns=p.stat().st_mtime_ns,
          archive_manifest=m,locations={str(k):[(n,o) for n,_,o in v] for k,v in result.items()}))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-preflight',action='store_true')
    parser.add_argument('--output',default='multicoin_100_50_50_preflight_v2')
    args=parser.parse_args()
    if not args.execute_preflight: parser.error('--execute-preflight required')
    s=helpers(); out=s.HERE/'generated'/args.output
    out.mkdir(exist_ok=True)
    cfg=TrialConfig(**json.loads((s.HERE/'gru/one_coin_trial_2026-09-18.json').read_text()))
    frozen_path=s.HERE/'generated/multicoin_100_50_50_preflight_v1/frozen_candidates.json'
    frozen=json.loads(frozen_path.read_text()) if frozen_path.exists() else {name:dict(day=day,target=n,candidates=candidates(day)) for name,day,n in SPLITS}
    write(out/'frozen_candidates.json',frozen)
    status=dict(status='preflighting',selection='Chronological on fixed dates; only >=100 SOL opening-buy exclusions permitted',
                splits={},exclusions=[],training_started=False,
                proposed_training=dict(max_epochs=100,patience=5,min_delta=.001),
                code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    if (out/'status.json').exists():
        status=json.loads((out/'status.json').read_text())
        if status['status']=='passed': return
        status.update(status='preflighting',error=None)
    write(out/'status.json',status)
    try:
        previous_end=None
        for name,day,n in SPLITS:
            fx,info=reference(day,out); selected=status['splits'].get(name,{}).get('coins',[]); indices={}
            status['splits'][name]=dict(day=day,fx=info,coins=selected)
            done={r['coin']['mint'] for r in selected}|{r['mint'] for r in status['exclusions'] if r['split']==name}
            for rank,ws in enumerate(frozen[name]['candidates'],1):
                if len(selected)==n: break
                coin=ws[0]
                if coin['mint'] in done: continue
                status['current']=dict(split=name,rank=rank,mint=coin['mint'],windows=ws)
                write(out/'status.json',status)
                if s.normalize_quote_mint(coin['quote_mint'])!=s.WSOL_MINT:
                    status['exclusions'].append(dict(split=name,mint=coin['mint'],reason='unsupported_non_SOL_quote',quote_mint=coin['quote_mint']))
                    status['selection']='Chronological SOL-quoted pools on fixed dates; >=100 SOL opening-buy gate; no outcome exclusions'
                    write(out/'status.json',status)
                    continue
                if previous_end is not None and coin['migrated_epoch']<previous_end:
                    raise ValueError('Coverage overlaps earlier split; no silent boundary adjustment')
                locations={}
                for w in ws:
                    policy=w['policy_version']
                    if policy not in indices: indices[policy]=index_policy(day,policy,out)
                    locations[w['id']]=indices[policy].get(w['id'],[])
                source=CoinSource(day,coin,ws,locations)
                it=source.transactions()
                try: first=next(it,None)
                finally: it.close()
                if not first: raise ValueError('Missing opening swap')
                opening=dict(signature=first[0].signature,buy_lamports=[x.quote_lamports for x in first if x.buy])
                if any(a>=100_000_000_000 for a in opening['buy_lamports']):
                    status['exclusions'].append(dict(split=name,mint=coin['mint'],reason='opening_buy_ge_100_SOL',opening=opening))
                    continue
                print(f'{name}: checking coin {len(selected)+1}/{n} {coin["mint"]}',flush=True)
                tape,audit=inspect(source.transactions,source.graduation,fx,source.coverage_end,cfg,allow_empty_labels=True)
                selected.append(dict(coin=coin,windows=ws,opening=opening,inspection=audit))
                del tape
                write(out/'status.json',status)
                if len(selected)==n: break
            if len(selected)!=n: raise ValueError(f'Insufficient eligible coins on {day}')
            previous_end=max(w['end_epoch_exclusive'] for r in selected for w in r['windows'])
        status.update(status='passed',current=None)
        write(out/'status.json',status)
        print('Preflight passed; no training was performed by this script',flush=True)
    except BaseException as exc:
        status.update(status='blocked',error=f'{type(exc).__name__}: {exc}')
        write(out/'status.json',status); raise


if __name__=='__main__': main()
