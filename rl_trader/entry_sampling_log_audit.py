"""Read-only exact chunk-coverage audit; never invokes training or evaluation."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import statistics
import time


def audit(root, arm, seed):
    protocol = json.loads((root / 'protocol.json').read_text())
    changed = [p for p, h in protocol['source_hashes'].items()
               if hashlib.sha256(Path(p).read_bytes()).hexdigest() != h]
    assert not changed, changed
    run = root / f'{arm}_seed{seed}'
    # A currently appended final line may be incomplete. Only read complete lines.
    raw = (run / 'models/training_ledger.jsonl').read_bytes()
    lines = raw.split(b'\n')[:-1]
    steps = [r for line in lines if line and
             (r := json.loads(line)).get('event') == 'optimizer_step']
    assert [r['optimizer_step'] for r in steps] == list(range(1, len(steps)+1))
    assert len(steps) <= protocol['updates_per_run']
    with sqlite3.connect(f'file:{run}/replay/replay.sqlite?mode=ro', uri=True) as db:
        campaigns = dict(db.execute('select episode_id,campaign_id from episodes'))
    counts = {c: Counter() for c in set(campaigns.values())}
    actions = Counter()
    for row in steps:
        assert all(math.isfinite(v) for v in row['metrics'].values()
                   if isinstance(v, (int, float)))
        chunks = row['sampled_chunks']
        assert len(chunks) == 8
        assert [c['episode_id'] for c in chunks] == row['sampled_episode_ids']
        for c in chunks:
            n, start, end = c['decisions'], c['origin'], c['gradient_end']
            assert 0 <= start <= max(0, n-20)
            assert end == min(n, start+20)
            assert len(c['actions']) == end-start
            assert all(a in range(5) for a in c['actions'])
            actions.update(c['actions'])
            counter = counts[campaigns[c['episode_id']]]
            counter['chunks'] += 1
            counter['first_decision_inclusions'] += int(start == 0)
            counter['first_five_decision_inclusions'] += max(0, min(end, 5)-start)
    first = [v['first_decision_inclusions'] for v in counts.values()]
    return dict(arm=arm, seed=seed, optimizer_steps=len(steps),
                source_hashes_match=True, complete=(run/'COMPLETE.json').exists(),
                complete_ledger_lines_sha256=hashlib.sha256(b'\n'.join(lines)).hexdigest(),
                campaigns=len(counts), chunks=sum(v['chunks'] for v in counts.values()),
                first_decision_inclusions=sum(first), median_first_inclusions=statistics.median(first),
                campaigns_with_zero_first_inclusions=sum(x == 0 for x in first),
                gradient_action_counts=dict(actions), per_campaign=counts,
                note='Observed gradient-region inclusions, not expected counts or independent samples. Counts aggregate replay paths for each campaign.')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--arm', choices=['uniform', 'entry20'], required=True)
    p.add_argument('--seed', type=int, choices=[7, 17], required=True)
    args = p.parse_args()
    root = Path(__file__).resolve().parent.parent / 'data/rl_diagnostics/entry_sampling_v1'
    result = audit(root, args.arm, args.seed)
    out = root / 'log_audits'
    out.mkdir(exist_ok=True)
    path = out / f'{args.arm}_seed{args.seed}_{time.time_ns()}.json'
    with path.open('x') as f:
        json.dump(result, f, indent=2, sort_keys=True)
    print(json.dumps({k: v for k, v in result.items() if k != 'per_campaign'}, indent=2))
    print(path)


if __name__ == '__main__':
    main()
