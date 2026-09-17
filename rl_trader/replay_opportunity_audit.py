"""D06 finite replay-path oracle audit; no model, optimizer, or market loading."""
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3
import statistics
import numpy as np


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    root=Path(__file__).resolve().parent.parent
    run=root/'data/rl_diagnostics/real_one_step_comparison_v1/training'
    replay=run/'replay';ledger=run/'models/training_ledger.jsonl'
    out=root/'data/rl_diagnostics/continuous_improvement_v1/d06_replay_opportunity'
    out.mkdir(exist_ok=False)
    conn=sqlite3.connect(f'file:{replay}/replay.sqlite?mode=ro',uri=True)
    rows=conn.execute('SELECT episode_id,campaign_id,relative_path,variant_kind FROM episodes ORDER BY episode_id').fetchall()
    conn.close();assert len(rows)==1428
    traces=[]
    for f in (root/'data/rl_diagnostics/train_reentry_audit_v1').glob('*.json'):
        d=json.loads(f.read_text())
        if 'rows' in d:traces.append((f,d['rows']))
    assert len(traces)==119
    paths=[ledger,Path(__file__),root/'data/rl_diagnostics/continuous_improvement_v1/D06_REPLAY_PLAN.md']
    paths += [replay/r[2] for r in rows]+[f for f,_ in traces]
    paths += [p for p in [replay/'replay.sqlite',replay/'replay.sqlite-wal'] if p.exists()]
    hashes={str(p):digest(p) for p in paths}
    with (out/'protocol.json').open('x') as f:json.dump({'hashes':hashes,'index_rows':rows,'no_optimizer':True},f)
    draws=Counter();steps=[]
    for line in ledger.read_text().splitlines():
        d=json.loads(line);draws.update(d['sampled_episode_ids']);steps.append(d['optimizer_step'])
    assert steps==list(range(1,4001)) and sum(draws.values())==32000
    groups=defaultdict(list);kinds=defaultdict(list)
    for eid,cid,rel,kind in rows:
        with np.load(replay/rel,allow_pickle=False) as z:
            meta=json.loads(str(z['metadata']));assert meta['complete']
            assert z['dones'][-1] and not z['dones'][:-1].any()
            ret=float(z['rewards'].astype(float).sum())
        family='fixed' if '--fixed-' in eid else 'sticky' if '--sticky-' in eid else 'exploration'
        d={'episode_id':eid,'log_return':ret,'sample_draws':draws[eid],'family':family}
        groups[cid].append(d);kinds[family].append(d)
    learned={rr[0]['campaign_id']:rr[0]['realized_remaining_log_return'] for _,rr in traces}
    assert set(groups)==set(learned)
    coins=[]
    for cid,variants in groups.items():
        best=max(variants,key=lambda x:x['log_return'])
        coins.append({'campaign_id':cid,'learned_log_return':learned[cid],
            'best_stored':best,'any_positive':any(v['log_return']>0 for v in variants),
            'positive_sample_draws':sum(v['sample_draws'] for v in variants if v['log_return']>0)})
    summary={'coins':len(coins),'any_positive_path':sum(c['any_positive'] for c in coins),
        'positive_path_but_learned_loss':sum(c['any_positive'] and c['learned_log_return']<0 for c in coins),
        'positive_available_but_never_sampled':sum(c['any_positive'] and c['positive_sample_draws']==0 for c in coins),
        'median_best_path_draws':statistics.median(c['best_stored']['sample_draws'] for c in coins),
        'families':{k:{'paths':len(v),'positive_paths':sum(d['log_return']>0 for d in v),
                      'positive_draws':sum(d['sample_draws'] for d in v if d['log_return']>0)} for k,v in kinds.items()}}
    assert all(digest(Path(p))==h for p,h in hashes.items())
    with (out/'REPORT.json').open('x') as f:json.dump({'summary':summary,'coins':coins,
        'limitation':'Hindsight best among finite stored paths, not tradable policy. Draws do not establish profitable transitions entered gradient region.'},f,indent=2)
    print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
