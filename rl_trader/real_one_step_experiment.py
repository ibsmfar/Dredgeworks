"""Bounded one-knob diagnostic; train and reused development only, never test."""
import argparse
import hashlib
import json
import math
import os
import random
import time
from pathlib import Path

import numpy as np
import torch

from .cli import command_train, _load_policy, verified_partition
from .corpus_queue import atomic_json
from .scaler import FeatureScaler
from .trainer import rollout_episode
from .trajectory import TrajectoryStore


def main():
    repo = Path(__file__).resolve().parent.parent
    os.chdir(repo)
    out = repo / 'data/rl_diagnostics/real_one_step_comparison_v1'
    old = repo / 'data/rl_coin_agent_v6/training/cohort_seed7'
    split = repo / 'data/rl_coin_agent_v6/split_cohort_v1.json'
    corpus = repo / 'data/rl_coin_agent_v6/frozen_cohort_v1'
    out.mkdir(parents=True, exist_ok=False)
    protected = dict(original_final=old/'models/final.pt', original_scaler=old/'scaler.npz', split=split)
    hashes = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in protected.items()}
    assert hashes['original_final'] == '6dabdbfe8158b09510f062db3527f5eb32d5115382e5426addd5e68e2cf2d693'
    assert hashes['split'] == '1d9d1a24c380067d08835a953af3fd8545166256e1c0057f3b3b9056300f77d2'
    source_names = ['real_one_step_experiment.py', 'cli.py', 'trainer.py', 'model.py', 'replay.py',
                    'observed_environment.py', 'counterfactual.py', 'scaler.py']
    sources = {name: hashlib.sha256((repo/'rl_trader'/name).read_bytes()).hexdigest() for name in source_names}
    args = argparse.Namespace(trajectory_store=str(corpus), split_manifest=str(split), output=str(out/'training'),
        cycles=4, steps_per_cycle=1000, batch_size=8, n_step=1, scaler_frames_per_campaign=512,
        pool_fee_fraction=.003, network_fee_usd=.001, slippage_fraction=.005, max_trade_to_quote_reserve=.05,
        epsilon_start=1., epsilon_end=.1, bootstrap_counterfactuals=True,
        importance_beta_start=1., importance_beta_end=1., seed=7, device='cpu')
    atomic_json(out/'protocol.json', dict(created_at_unix=time.time(), arguments=vars(args),
        only_algorithm_change='n_step 10 -> 1, fresh seed 7 initialization; all other settings unchanged',
        hashes=hashes, source_hashes=sources, evaluation=['train', 'development'],
        evaluation_note='Development is reused and exploratory, NOT fresh validation. Test remains untouched.',
        budget='Exactly 4000 updates. Evaluate final checkpoint only; no early-checkpoint selection or extensions.',
        primary_comparison='Paired mean log return versus original final; also compare with flat zero return.',
        secondary_metrics=['mean/median return', 'wins', 'drawdown', 'exposure', 'fill counts', 'per-coin returns'],
        limitations='One seed, no proof of edge; synthetic results do not establish market signal.',
        deployment=False, reward_changes=False))
    started = time.time()
    def status(state, **kwargs):
        value = dict(state=state, pid=os.getpid(), updated_at_unix=time.time(), elapsed_seconds=time.time()-started, **kwargs)
        atomic_json(out/'status.json', value)
        print(json.dumps(value), flush=True)
    try:
        torch.set_num_threads(4)
        status('training', budget_updates=4000)
        command_train(args)
        run = out/'training'
        original_config = json.loads((old/'run_config.json').read_text())
        new_config = json.loads((run/'run_config.json').read_text())
        expected = json.loads(json.dumps(original_config))
        expected['agent']['n_step'] = 1
        assert new_config == expected, 'Unexpected configuration/scaler difference'
        initial_old = torch.load(old/'models/initial.pt', map_location='cpu', weights_only=False)
        initial_new = torch.load(run/'models/initial.pt', map_location='cpu', weights_only=False)
        assert all(torch.equal(initial_old['online'][k], v) for k, v in initial_new['online'].items()), 'Different initial weights'
        atomic_json(out/'integrity.json', dict(initial_weights_identical=True, only_config_change='n_step', scaler_identical=True))
        torch.set_num_threads(1)
        scaler = FeatureScaler.load(run/'scaler.npz')
        model, environment = _load_policy(run/'models/final.pt', len(scaler.feature_names), torch.device('cpu'))
        store = TrajectoryStore(corpus)
        manifest = json.loads(split.read_text())
        reports = {}
        try:
            for partition in ('train', 'development'):
                reference = json.loads((old/f'learning_audit_v1/{partition}.json').read_text())
                previous = {r['campaign_id']: r['final'] for r in reference['per_campaign']}
                rows = []
                for t in verified_partition(store, manifest, partition):
                    diagnostics = {}
                    episode = rollout_episode(t, model, environment, epsilon=0., policy_version='one-step-final-4000',
                        device=torch.device('cpu'), rng=random.Random(0), scaler=scaler, diagnostics=diagnostics)
                    log_return = float(np.asarray(episode.rewards, dtype=np.float64).sum())
                    targets = np.asarray([environment.exposure_levels[int(a)] for a in episode.actions])
                    prior = previous[t.campaign_id]
                    rows.append(dict(campaign_id=t.campaign_id, mint=t.mint, log_return=log_return,
                        return_fraction=math.expm1(log_return), mean_target=float(targets.mean()),
                        max_target=float(targets.max()), diagnostics=diagnostics, original=prior))
                    if len(rows) % 10 == 0: status('evaluating', partition=partition, coins=len(rows))
                returns = np.asarray([r['return_fraction'] for r in rows])
                logs = np.asarray([r['log_return'] for r in rows])
                old_returns = np.asarray([r['original']['return_fraction'] for r in rows])
                old_logs = np.log1p(np.maximum(old_returns, -1+1e-12))
                report = dict(partition=partition, reused_development=partition=='development', per_campaign=rows,
                    summary=dict(coins=len(rows), mean_return=float(returns.mean()), median_return=float(np.median(returns)),
                        mean_log_return=float(logs.mean()), original_mean_return=float(old_returns.mean()),
                        original_mean_log_return=float(old_logs.mean()), paired_mean_log_improvement=float((logs-old_logs).mean()),
                        improved_coins=int((returns>old_returns+1e-6).sum()), positive_coins=int((returns>1e-8).sum()),
                        flat_coins=int((np.abs(returns)<=1e-8).sum()), mean_target=float(np.mean([r['mean_target'] for r in rows])),
                        paper_fills=sum(r['diagnostics']['paper_trade_count'] for r in rows)))
                atomic_json(out/f'{partition}_final.json', report)
                reports[partition] = report['summary']
        finally:
            store.close()
        assert all(hashlib.sha256(p.read_bytes()).hexdigest()==hashes[k] for k,p in protected.items())
        assert all(hashlib.sha256((repo/'rl_trader'/name).read_bytes()).hexdigest()==sha for name,sha in sources.items())
        atomic_json(out/'RESULTS.json', dict(summary=reports, original_hashes_unchanged=True, source_hashes_unchanged=True,
            final_checkpoint_sha256=hashlib.sha256((run/'models/final.pt').read_bytes()).hexdigest(),
            no_deployment=True, no_test_evaluation=True))
        status('complete', summary=reports)
    except Exception as exc:
        status('failed', error=repr(exc))
        raise


if __name__ == '__main__':
    main()
