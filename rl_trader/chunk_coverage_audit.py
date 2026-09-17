"""Expected entry-transition exposure under the existing random-chunk sampler."""
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np

from .cli import verified_partition
from .corpus_queue import atomic_json
from .trajectory import TrajectoryStore


def origin_coverage(decisions, unroll=20):
    """Number of uniform chunk origins whose gradient region contains each step."""
    origins = max(0, decisions-unroll)+1
    counts = np.zeros(decisions, dtype=np.int64)
    for start in range(origins):
        counts[start:min(start+unroll, decisions)] += 1
    return counts, origins


def main():
    repo = Path(__file__).resolve().parent.parent
    run = repo/'data/rl_coin_agent_v6/training/cohort_seed7'
    out = repo/'data/rl_diagnostics/real_chunk_coverage_v1'
    out.mkdir(parents=True, exist_ok=False)
    ledger = run/'models/training_ledger.jsonl'
    split = repo/'data/rl_coin_agent_v6/split_cohort_v1.json'
    events = [json.loads(line) for line in ledger.read_text().splitlines()]
    events = [r for r in events if r.get('event')=='optimizer_step']
    draws = Counter()
    for event in events:
        for episode in event['sampled_episode_ids']:
            campaign = episode.split('--cf-v1--')[0] if '--cf-v1--' in episode else episode.rsplit('-',1)[0]
            draws[campaign] += 1
    atomic_json(out/'protocol.json', dict(partition='train', optimizer=False,
        ledger_sha256=hashlib.sha256(ledger.read_bytes()).hexdigest(),
        split_sha256=hashlib.sha256(split.read_bytes()).hexdigest(),
        measurement='Actual campaign sample counts, expected transition coverage conditional on uniform random chunk origins.',
        limitation='Chunk origins were not logged: these are expected counts, NOT observed counts. No sampler change.'))
    store = TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    rows = []
    try:
        for t in verified_partition(store, json.loads(split.read_text()), 'train'):
            # reset at frame29; advance min(index+30,last), stopping at last.
            decisions = (len(t.features)-30+29)//30
            coverage, origins = origin_coverage(decisions)
            n = draws[t.campaign_id]
            expected = coverage*n/origins
            rows.append(dict(campaign_id=t.campaign_id, mint=t.mint, decisions=decisions,
                sampled_episodes=n, possible_origins=origins, expected_first_decision=float(expected[0]),
                expected_max_interior_decision=float(expected.max()),
                expected_first_five_decisions=float(expected[:5].sum()),
                theoretical_boundary_to_interior_ratio=float(coverage[0]/coverage.max())))
        assert set(draws)=={r['campaign_id'] for r in rows}
        summary = dict(coins=len(rows), optimizer_steps=len(events), episode_draws=sum(draws.values()),
            first_decision_expected_updates_total=sum(r['expected_first_decision'] for r in rows),
            median_expected_first_decision=float(np.median([r['expected_first_decision'] for r in rows])),
            coins_under_one_expected_first_decision=sum(r['expected_first_decision']<1 for r in rows),
            coins_under_five_expected_first_decisions=sum(r['expected_first_decision']<5 for r in rows),
            coins_twenty_fold_boundary_disadvantage=sum(r['theoretical_boundary_to_interior_ratio']<=.05 for r in rows),
            minimum_decisions=min(r['decisions'] for r in rows), maximum_decisions=max(r['decisions'] for r in rows))
        atomic_json(out/'RESULTS.json', dict(summary=summary, per_campaign=rows))
        print(json.dumps(summary), flush=True)
    finally:
        store.close()


if __name__ == '__main__':
    main()
