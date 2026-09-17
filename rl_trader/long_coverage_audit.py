"""D07b existing 4000-update TRAIN coverage; no optimizer or evaluation."""
from collections import defaultdict
import json
from pathlib import Path
import sqlite3
import numpy as np
from .gradient_coverage_audit import digest


def main():
    root=Path(__file__).resolve().parent.parent
    out=root/'data/rl_diagnostics/continuous_improvement_v1/d07b_long_coverage'
    out.mkdir(exist_ok=False);report={}
    for seed in (7,17):
        run=root/f'data/rl_diagnostics/entry_sampling_v1/uniform_seed{seed}'
        ledger=run/'models/training_ledger.jsonl';replay=run/'replay'
        with sqlite3.connect(f'file:{replay}/replay.sqlite?mode=ro',uri=True) as db:
            rows=db.execute('select episode_id,campaign_id,relative_path from episodes order by episode_id').fetchall()
        paths=[ledger,Path(__file__),root/'rl_trader/gradient_coverage_audit.py']+[replay/r[2] for r in rows]
        paths += [p for p in [replay/'replay.sqlite',replay/'replay.sqlite-wal'] if p.exists()]
        hashes={str(p):digest(p) for p in paths}
        with (out/f'protocol_{seed}.json').open('x') as f:json.dump({'hashes':hashes,'index':rows,'registered_in':'RESEARCH_LEDGER.md D07 entry'},f)
        episodes={}
        for eid,cid,rel in rows:
            with np.load(replay/rel,allow_pickle=False) as z:
                episodes[eid]=(cid,z['rewards'].copy(),z['actions'].copy(),np.zeros(len(z['actions']),np.int32))
        steps=0
        for line in ledger.read_text().splitlines():
            d=json.loads(line);steps+=1;assert d['optimizer_step']==steps
            for c in d['sampled_chunks']:
                _,_,actions,counts=episodes[c['episode_id']];a,b=c['origin'],c['gradient_end']
                assert np.array_equal(actions[a:b],c['actions']);counts[a:b]+=1
        assert steps==4000
        results={}
        for family in ('all','bootstrap'):
            for name in ('positive','negative','zero','gain_over10pct','loss_over10pct'):
                vals=[];coins=defaultdict(list)
                for eid,(cid,r,_,counts) in episodes.items():
                    if family=='bootstrap' and '--cf-v1--' not in eid:continue
                    mask={'positive':r>0,'negative':r<0,'zero':r==0,'gain_over10pct':r>np.log(1.1),'loss_over10pct':r<np.log(.9)}[name]
                    v=counts[mask].tolist();vals.extend(v);coins[cid].extend(v)
                a=np.array(vals)
                results[f'{family}_{name}']={'transitions':len(a),'never_included_fraction':float((a==0).mean()),
                    'mean_inclusions':float(a.mean()),'equal_coin_uncovered':float(np.mean([np.mean(np.array(v)==0) for v in coins.values() if v]))}
        assert all(digest(Path(p))==h for p,h in hashes.items());report[str(seed)]=results
    with (out/'REPORT.json').open('x') as f:json.dump(report,f,indent=2)
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
