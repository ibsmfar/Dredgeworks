"""Read-only coverage of flat/weakening TRAIN replay states in the prior run."""
from collections import Counter
import json
from pathlib import Path
import sqlite3
import numpy as np
from .chunk_coverage_audit import origin_coverage
from .corpus_queue import atomic_json


def main():
    root=Path('data/rl_diagnostics/train_reentry_audit_v1')
    run=Path('data/rl_diagnostics/real_one_step_comparison_v1/training')
    market={}
    for p in root.glob('*.json'):
        if p.name in {'protocol.json','RESULTS.json','REPLAY_COVERAGE.json'}:continue
        record=json.loads(p.read_text())
        if 'rows' not in record:continue
        rows=record['rows'];market[rows[0]['campaign_id']]=np.array([r['recent_return60'] is not None and r['recent_return60']<0 for r in rows])
    assert len(market)==119
    draws=Counter()
    for line in (run/'models/training_ledger.jsonl').read_text().splitlines():
        e=json.loads(line)
        if e.get('event')=='optimizer_step':draws.update(e['sampled_episode_ids'])
    db=sqlite3.connect(f'file:{run}/replay/replay.sqlite?mode=ro',uri=True)
    available=Counter();expected=Counter();campaigns={i:set() for i in range(5)}
    episode_count=0
    for eid,cid,path in db.execute('select episode_id,campaign_id,relative_path from episodes'):
        assert cid in market
        with np.load(run/'replay'/path,allow_pickle=False) as data:
            actions=data['actions'];positions=data['position_states']
            assert len(actions)==len(market[cid])
            mask=(positions[:,1]<=1e-8)&market[cid]
            counts,origins=origin_coverage(len(actions))
            inclusion=counts*draws[eid]/origins
            for a in range(5):
                selected=mask&(actions==a)
                available[a]+=int(selected.sum());expected[a]+=float(inclusion[selected].sum())
                if selected.any():campaigns[a].add(cid)
        episode_count+=1
    result=dict(episodes=episode_count,episode_draws=sum(draws.values()),
                available_flat_weakening_transitions=dict(available),
                expected_gradient_inclusions=dict(expected),campaign_counts={a:len(s) for a,s in campaigns.items()},
                limitation='Prior run did not log chunk origins. Expected counts condition on actual episode draws and uniform origins; not observed gradient counts or importance-weighted influence. Flat means actual exposure <=1e-8. Weakening is contemporaneous60s return. Same market time is not necessarily identical recurrent memory or account state. Multiple variants and times are correlated.')
    target=root/'REPLAY_COVERAGE.json';assert not target.exists()
    atomic_json(target,result);print(json.dumps(result))


if __name__=='__main__':main()
