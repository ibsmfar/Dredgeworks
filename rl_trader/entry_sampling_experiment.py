"""Two-seed matched-budget entry sampling ablation; TRAIN/DEV only."""
import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
import numpy as np
import torch
from . import cli
from .trainer import Trainer,rollout_episode
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore
from .corpus_queue import atomic_json
from .fresh_validation_prepare import digest

ROOT=Path(__file__).resolve().parent.parent
OUT=ROOT/'data/rl_diagnostics/entry_sampling_v1'


class EntryTrainer(Trainer):
    def _choose_chunk_origin(self, maximum_origin):
        if not hasattr(self,'entry_rng'):
            self.entry_rng=random.Random(self.config.random_seed+913)
        if maximum_origin and self.entry_rng.random()<.2:
            return 0
        return super()._choose_chunk_origin(maximum_origin)


def worker(arm,seed):
    run=OUT/f'{arm}_seed{seed}'
    if arm=='entry20': cli.Trainer=EntryTrainer
    torch.set_num_threads(4)
    args=argparse.Namespace(trajectory_store=str(ROOT/'data/rl_coin_agent_v6/frozen_cohort_v1'),
        split_manifest=str(ROOT/'data/rl_coin_agent_v6/split_cohort_v1.json'),output=str(run),
        cycles=4,steps_per_cycle=1000,batch_size=8,n_step=1,scaler_frames_per_campaign=512,
        pool_fee_fraction=.003,network_fee_usd=.001,slippage_fraction=.005,max_trade_to_quote_reserve=.05,
        epsilon_start=1.,epsilon_end=.1,bootstrap_counterfactuals=True,
        importance_beta_start=1.,importance_beta_end=1.,seed=seed,device='cpu')
    cli.command_train(args)
    torch.set_num_threads(1)
    scaler=FeatureScaler.load(run/'scaler.npz')
    model,environment=cli._load_policy(run/'models/final.pt',len(scaler.feature_names),torch.device('cpu'))
    store=TrajectoryStore(Path(args.trajectory_store)); split=json.loads(Path(args.split_manifest).read_text())
    for partition in ('train','development'):
        rows=[]
        for t in cli.verified_partition(store,split,partition):
            diag={}
            e=rollout_episode(t,model,environment,epsilon=0.,policy_version='entry-sampling-final',
                             device=torch.device('cpu'),rng=random.Random(0),scaler=scaler,diagnostics=diag)
            rows.append(dict(mint=t.mint,campaign_id=t.campaign_id,return_=diag['final_equity_usd']/500-1,
                             log_return=float(np.asarray(e.rewards,dtype=np.float64).sum()),**diag))
        atomic_json(run/f'{partition}.json',dict(partition=partition,reused_development=True,rows=rows,
                    mean_return=float(np.mean([r['return_'] for r in rows])),
                    median_return=float(np.median([r['return_'] for r in rows])),
                    mean_log_return=float(np.mean([r['log_return'] for r in rows]))))
    atomic_json(run/'COMPLETE.json',dict(arm=arm,seed=seed,final_sha256=digest(run/'models/final.pt')))


def main():
    p=argparse.ArgumentParser();p.add_argument('--worker',choices=['uniform','entry20']);p.add_argument('--seed',type=int)
    a=p.parse_args();os.chdir(ROOT)
    if a.worker: return worker(a.worker,a.seed)
    OUT.mkdir(exist_ok=False)
    sources={str(p):digest(p) for p in (ROOT/'rl_trader').glob('*.py')}
    atomic_json(OUT/'protocol.json',dict(seeds=[7,17],arms=['uniform','entry20'],updates_per_run=4000,
        only_change='20% origin-zero mixture versus uniform chunk origins; all arms n_step1',
        rewards_unchanged=True,evaluation=['train','development'],fresh64_excluded=True,test28_excluded=True,
        source_hashes=sources,primary='Paired mean log return on reused DEVELOPMENT for both seeds; not fresh evidence',
        no_deployment=True,no_extra_budget=True,
        note='Entry emphasis deliberately changes transition sampling; it does not force buying. All final checkpoints reported. No best-checkpoint selection.'))
    for seed in (7,17):
        for arm in ('uniform','entry20'):
            with (OUT/f'{arm}_seed{seed}.log').open('w') as log:
                child=subprocess.Popen([sys.executable,'-u','-m',__spec__.name,'--worker',arm,'--seed',str(seed)],stdout=log,stderr=subprocess.STDOUT)
                while child.poll() is None:
                    atomic_json(OUT/'status.json',dict(state='running',pid=os.getpid(),child_pid=child.pid,arm=arm,seed=seed,updated_at=time.time()))
                    time.sleep(5)
                if child.returncode:
                    atomic_json(OUT/'status.json',dict(state='failed',arm=arm,seed=seed,exit_code=child.returncode))
                    raise RuntimeError('worker failed; inspect log, do not overwrite completed artifacts')
    atomic_json(OUT/'status.json',dict(state='complete_pending_comparison',updated_at=time.time()))


if __name__=='__main__':main()
