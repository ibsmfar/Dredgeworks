"""E04 process-local quantile loss smoothing screen; production unchanged."""
import argparse
import os
import subprocess
import sys
import time
from . import trainer, return_tail_screen as shared
from .corpus_queue import atomic_json
from .fresh_validation_prepare import digest

ROOT=shared.ROOT
OUT=ROOT/'data/rl_diagnostics/continuous_improvement_v1/e04_loss_smoothing'
ORIGINAL_LOSS=trainer.quantile_huber_loss


def small_loss(prediction,target):return ORIGINAL_LOSS(prediction,target,kappa=.1)


def main():
    p=argparse.ArgumentParser();p.add_argument('--worker',choices=['baseline','small'])
    p.add_argument('--seed',type=int,choices=[7,17]);p.add_argument('--launch',action='store_true')
    a=p.parse_args()
    if a.worker:
        if a.seed is None:p.error('seed required')
        shared.OUT=OUT/a.worker
        if a.worker=='small':trainer.quantile_huber_loss=small_loss
        shared.worker('baseline',a.seed)
        return
    if not a.launch:return
    OUT.mkdir(exist_ok=False)
    protocol=dict(source_hashes={str(f):digest(f) for f in (ROOT/'rl_trader').glob('*.py')},
        plan_sha256=digest(OUT.parent/'E04_SCREEN_PLAN.md'),
        split_sha256=digest(ROOT/'data/rl_coin_agent_v6/split_cohort_v1.json'),
        seeds=[7,17],arms=['baseline','small'],updates_per_run=1000,
        loss_kappa={'baseline':1.,'small':.1},no_deployment=True,no_test_access=True)
    atomic_json(OUT/'protocol.json',protocol)
    for arm in protocol['arms']:
        (OUT/arm).mkdir();atomic_json(OUT/arm/'protocol.json',protocol)
    for seed in protocol['seeds']:
        for arm in protocol['arms']:
            with (OUT/f'{arm}_seed{seed}.log').open('x') as log:
                child=subprocess.Popen([sys.executable,'-u','-m',__spec__.name,'--worker',arm,'--seed',str(seed)],
                    cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                while child.poll() is None:
                    atomic_json(OUT/'status.json',dict(state='running',pid=os.getpid(),child_pid=child.pid,
                        arm=arm,seed=seed,updated_at=time.time()))
                    time.sleep(5)
                if child.returncode:
                    atomic_json(OUT/'status.json',dict(state='failed',arm=arm,seed=seed,exit_code=child.returncode))
                    raise RuntimeError('Preserve artifacts and triage worker failure')
    atomic_json(OUT/'status.json',dict(state='complete_pending_comparison',updated_at=time.time()))


if __name__=='__main__':main()
