"""E02 isolated matched screen. No launch until E01 final report exists."""
import argparse
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time
import numpy as np
import torch
from . import cli
from .corpus_queue import atomic_json
from .experimental_tail_scaler import ReturnTailScaler
from .fresh_validation_prepare import digest
from .frozen_action_trace import traced_rollout
from .scaler import FeatureScaler
from .trainer import rollout_episode
from .trajectory import TrajectoryStore

ROOT=Path(__file__).resolve().parent.parent
OUT=ROOT/'data/rl_diagnostics/continuous_improvement_v1/e02_return_tail'


def arguments(run,seed):
    return argparse.Namespace(trajectory_store=str(ROOT/'data/rl_coin_agent_v6/frozen_cohort_v1'),
        split_manifest=str(ROOT/'data/rl_coin_agent_v6/split_cohort_v1.json'),output=str(run),
        cycles=4,steps_per_cycle=250,batch_size=8,n_step=1,scaler_frames_per_campaign=512,
        pool_fee_fraction=.003,network_fee_usd=.001,slippage_fraction=.005,max_trade_to_quote_reserve=.05,
        epsilon_start=1.,epsilon_end=.1,bootstrap_counterfactuals=True,
        importance_beta_start=1.,importance_beta_end=1.,seed=seed,device='cpu')


def verify_sources():
    protocol=json.loads((OUT/'protocol.json').read_text())
    bad=[p for p,h in protocol['source_hashes'].items() if digest(Path(p))!=h]
    if bad: raise ValueError(f'Frozen E02 sources changed: {bad}')


def worker(arm,seed):
    verify_sources()
    started=time.monotonic()
    run=OUT/f'{arm}_seed{seed}'
    cls=FeatureScaler if arm=='baseline' else ReturnTailScaler
    if arm=='tail': cli.FeatureScaler=ReturnTailScaler
    torch.set_num_threads(4)
    cli.command_train(arguments(run,seed))
    torch.set_num_threads(1)
    config=json.loads((run/'run_config.json').read_text())
    assert digest(run/'scaler.npz')==config['scaler_sha256']
    scaler=cls.load(run/'scaler.npz')
    model,environment=cli._load_policy(run/'models/final.pt',len(scaler.feature_names),torch.device('cpu'))
    model_hash=digest(run/'models/final.pt')
    split=json.loads(Path(arguments(run,seed).split_manifest).read_text())
    store=TrajectoryStore(Path(arguments(run,seed).trajectory_store))
    try:
        for partition in ('train','development'):
            rows=[]
            trajectory_hashes={}
            trace_dir=run/f'{partition}_traces'
            trace_dir.mkdir(exist_ok=False)
            for t in cli.verified_partition(store,split,partition):
                diag={}
                e,events=traced_rollout(t,model,environment,epsilon=0.,policy_version='e02-final',
                    device=torch.device('cpu'),rng=random.Random(0),scaler=scaler,diagnostics=diag)
                with (trace_dir/f'{t.campaign_id}.npz').open('xb') as f:
                    np.savez_compressed(f,actions=e.actions,position_states=e.position_states,
                                        rewards=e.rewards,dones=e.dones)
                with (trace_dir/f'{t.campaign_id}.json').open('x') as f:
                    json.dump(events,f,sort_keys=True)
                buys=[r for r in events if r['traded_usd']>0 and r['token_change']>0]
                requested=np.asarray(environment.exposure_levels)[e.actions]
                rows.append(dict(mint=t.mint,campaign_id=t.campaign_id,
                    return_=diag['final_equity_usd']/environment.starting_equity_usd-1,
                    log_return=float(e.rewards.astype(np.float64).sum()),
                    mean_requested_exposure=float(requested.mean()),
                    mean_pre_action_actual_exposure=float(e.position_states[:,1].mean()),
                    first_buy_fill_timestamp_ms=buys[0]['fill_timestamp_ms'] if buys else None,
                    decisions=len(e.actions), **diag))
                trajectory_hashes[t.campaign_id]=split['trajectory_sha256'][t.campaign_id]
            atomic_json(run/f'{partition}.json',dict(partition=partition,rows=rows,
                mean_return=float(np.mean([r['return_'] for r in rows])),
                median_return=float(np.median([r['return_'] for r in rows])),
                mean_log_return=float(np.mean([r['log_return'] for r in rows])),
                trajectory_hashes=trajectory_hashes,scaler_sha256=config['scaler_sha256'],
                model_sha256=model_hash,transform='legacy' if arm=='baseline' else ReturnTailScaler.VERSION,
                limitation='Reused development. Exposure is decision-sampled, not a time-weighted portfolio allocation. Action request is not a fill.'))
    finally: store.close()
    verify_sources()
    assert digest(run/'models/final.pt')==model_hash
    atomic_json(run/'COMPLETE.json',dict(arm=arm,seed=seed,elapsed_seconds=time.monotonic()-started,
                                       final_sha256=model_hash))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--worker',choices=['baseline','tail'])
    p.add_argument('--seed',type=int,choices=[7,17])
    p.add_argument('--launch',action='store_true')
    a=p.parse_args()
    if a.worker:
        if a.seed is None: p.error('--seed required with worker')
        return worker(a.worker,a.seed)
    if not a.launch:
        print('Prepared only. --launch requires completed E01 comparison and an unused E02 output directory.')
        return
    prerequisite=ROOT/'data/rl_diagnostics/entry_sampling_v1/final_comparison/REPORT.json'
    if not prerequisite.exists(): raise RuntimeError('Finish E01 comparison before launching E02')
    OUT.mkdir(exist_ok=False)
    plan=OUT.parent/'E02_SCREEN_PLAN.md'
    atomic_json(OUT/'protocol.json',dict(plan_sha256=digest(plan),
        previous_comparison_sha256=digest(prerequisite),
        split_sha256=digest(ROOT/'data/rl_coin_agent_v6/split_cohort_v1.json'),
        source_hashes={str(p):digest(p) for p in (ROOT/'rl_trader').glob('*.py')},
        seeds=[7,17],arms=['baseline','tail'],updates_per_run=1000,
        cycles=4,steps_per_cycle=250,primary='paired reused-DEV mean log return',
        minimum_log_improvement_each_seed=.02,no_test_access=True,no_deployment=True))
    for seed in (7,17):
        for arm in ('baseline','tail'):
            verify_sources()
            with (OUT/f'{arm}_seed{seed}.log').open('x') as log:
                child=subprocess.Popen([sys.executable,'-u','-m',__spec__.name,'--worker',arm,'--seed',str(seed)],
                    cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                while child.poll() is None:
                    atomic_json(OUT/'status.json',dict(state='running',pid=os.getpid(),child_pid=child.pid,
                                                     arm=arm,seed=seed,updated_at=time.time()))
                    time.sleep(5)
                if child.returncode:
                    atomic_json(OUT/'status.json',dict(state='failed',arm=arm,seed=seed,exit_code=child.returncode))
                    raise RuntimeError('Worker failed: preserve artifacts and inspect; do not blindly restart')
    atomic_json(OUT/'status.json',dict(state='complete_pending_comparison',updated_at=time.time()))


if __name__=='__main__': main()
