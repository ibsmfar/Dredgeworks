"""D07 read-only reward-transition inclusion audit."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3
import numpy as np


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    root=Path(__file__).resolve().parent.parent
    out=root/'data/rl_diagnostics/continuous_improvement_v1/d07_gradient_coverage'
    out.mkdir(exist_ok=False)
    allreports={}
    for seed in (7,17):
        run=root/f'data/rl_diagnostics/continuous_improvement_v1/e03_target_refresh/baseline/baseline_seed{seed}'
        replay=run/'replay';ledger=run/'models/training_ledger.jsonl'
        with sqlite3.connect(f'file:{replay}/replay.sqlite?mode=ro',uri=True) as db:
            rows=db.execute('SELECT episode_id,campaign_id,relative_path FROM episodes ORDER BY episode_id').fetchall()
        paths=[ledger,Path(__file__),out.parent/'D07_COVERAGE_PLAN.md']+[replay/r[2] for r in rows]
        paths += [f for f in [replay/'replay.sqlite',replay/'replay.sqlite-wal'] if f.exists()]
        hashes={str(f):digest(f) for f in paths}
        with (out/f'protocol_{seed}.json').open('x') as f:json.dump({'hashes':hashes,'index_rows':rows},f)
        episodes={}
        for eid,cid,rel in rows:
            with np.load(replay/rel,allow_pickle=False) as z:
                episodes[eid]={'campaign':cid,'rewards':z['rewards'].copy(),
                               'actions':z['actions'].copy(),'counts':np.zeros(len(z['actions']),np.int32)}
        steps=0
        for line in ledger.read_text().splitlines():
            d=json.loads(line);steps+=1;assert d['optimizer_step']==steps
            for c in d['sampled_chunks']:
                e=episodes[c['episode_id']];a,b=c['origin'],c['gradient_end']
                assert np.array_equal(e['actions'][a:b],c['actions'])
                e['counts'][a:b]+=1
        assert steps==1000
        report={}
        for family in ('all','bootstrap'):
            for name in ('positive','negative','zero','gain_over10pct','loss_over10pct'):
                counts=[];coins=defaultdict(list)
                for eid,e in episodes.items():
                    if family=='bootstrap' and '--cf-v1--' not in eid:continue
                    r=e['rewards'];mask={'positive':r>0,'negative':r<0,'zero':r==0,
                        'gain_over10pct':r>np.log(1.1),'loss_over10pct':r<np.log(.9)}[name]
                    vals=e['counts'][mask];counts.extend(vals.tolist());coins[e['campaign']].extend(vals.tolist())
                a=np.array(counts)
                report[f'{family}_{name}']={'transitions':len(a),'never_included_fraction':float((a==0).mean()),
                    'mean_inclusions':float(a.mean()),'equal_coin_uncovered':float(np.mean([
                        np.mean(np.array(v)==0) for v in coins.values() if v]))}
        assert all(digest(Path(f))==h for f,h in hashes.items())
        allreports[str(seed)]=report
    with (out/'REPORT.json').open('x') as f:json.dump(allreports,f,indent=2)
    print(json.dumps(allreports,indent=2))


if __name__=='__main__':main()
