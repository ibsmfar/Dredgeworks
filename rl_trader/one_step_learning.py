"""One-knob synthetic comparison: one-step rather than ten-step Q targets."""
import hashlib
import json
import os
import time
from dataclasses import asdict
from pathlib import Path

import torch
from .config import AgentConfig, EnvironmentConfig, OBSERVED_EXECUTION
from .corpus_queue import atomic_json
from .counterfactual import generate_counterfactuals
from .replay import PersistentReplayBuffer
from .reversal_learning import make_pairs, evaluate
from .scaler import FeatureScaler
from .trainer import Trainer
from .trajectory import TrajectoryStore


def main():
    repo=Path(__file__).resolve().parent.parent
    out=repo/'data/rl_diagnostics/pullback_reversal_one_step_v1'
    out.mkdir(parents=True,exist_ok=False)
    torch.set_num_threads(4)
    env=EnvironmentConfig(execution_model=OBSERVED_EXECUTION,pool_fee_fraction=.003,
        slippage_fraction=.005,network_fee_usd_per_swap=.001)
    configs=[AgentConfig(batch_size=8,importance_beta=1.,random_seed=s,n_step=1) for s in (7,19)]
    protected=repo/'data/rl_coin_agent_v6/training/cohort_seed7/models/final.pt'
    digest=hashlib.sha256(protected.read_bytes()).hexdigest()
    base=repo/'data/rl_diagnostics/pullback_reversal_v1/protocol.json'
    protocol=dict(purpose='Targeted synthetic credit-assignment comparison; not real-market edge',
        baseline_protocol_sha256=hashlib.sha256(base.read_bytes()).hexdigest(),
        changed_setting='AgentConfig.n_step:10 -> 1 ONLY; shorter backup, unchanged log-equity reward.',
        agents=[asdict(c) for c in configs],env=asdict(env),steps_per_seed=2400,seeds=[7,19],
        generator=dict(train=503,heldout=607,train_pairs=8,heldout_pairs=4,seconds=480),
        protected_checkpoint_sha256=digest,
        source_sha256={n:hashlib.sha256((repo/'rl_trader'/n).read_bytes()).hexdigest()
            for n in ('one_step_learning.py','reversal_learning.py','controlled_learning.py','trainer.py','model.py','observed_environment.py','replay.py')},
        scoring='Exactly the baseline evaluator and fixed pass_score; same heldout paths at final only. No intermediate checkpoint selection, thresholds or extra updates.',
        hypothesis='Ten-step backups sum rewards from later potentially poor behaviour actions. One-step removes those intermediate behaviour rewards but bootstraps more; it may learn slowly or fail. No claim this is the proven cause of real losses.',
        schedule='Same counterfactual8/TRAIN path and epsilon1/.7/.4/.1 rollouts at0/600/1200/1800. Same target refresh2000 and400 further steps. Fresh weights.',
        limits='Synthetic controls and training-only real diagnostics prompted this comparison before baseline heldout policy results. No real test access, live deploy, reward shaping or use of synthetic experience in real replay.')
    atomic_json(out/'protocol.json',protocol)
    start=time.time()
    def status(**fields):
        v=dict(pid=os.getpid(),updated_at_unix=time.time(),elapsed_seconds=time.time()-start,**fields)
        atomic_json(out/'status.json',v)
        print(json.dumps(v),flush=True)
    paths,meta=make_pairs('train',503,8)
    store=TrajectoryStore(out/'synthetic_trajectories')
    for t in paths: store.put(t)
    scaler=FeatureScaler.fit(paths)
    scaler.save(out/'scaler.npz')
    results=[]
    try:
        for config in configs:
            run=out/f'seed{config.random_seed}'
            replay=PersistentReplayBuffer(run/'replay')
            trainer=Trainer(134,env,config,replay,run,device='cpu',scaler=scaler)
            trainer.save_checkpoint(run/'initial.pt',{})
            for t in paths: replay.add_many(generate_counterfactuals(t,env))
            initial=evaluate(paths,meta,trainer,scaler)
            atomic_json(run/'train_0000.json',initial)
            status(state='training',seed=config.random_seed,step=0,summary=initial['summary'])
            for epsilon in (1.,.7,.4,.1):
                trainer.collect_rollouts(paths,epsilon)
                for _ in range(600):
                    metrics=trainer.train_step()
                    if trainer.step_count%50==0:
                        status(state='training',seed=config.random_seed,step=trainer.step_count,metrics=metrics)
                    if trainer.step_count==2000:
                        same=all(torch.equal(trainer.online.state_dict()[k],trainer.target.state_dict()[k]) for k in trainer.online.state_dict())
                        if not same: raise RuntimeError('target refresh failed')
                        atomic_json(run/'target_refresh_2000.json',dict(step=2000,online_equals_target=same))
                report=evaluate(paths,meta,trainer,scaler)
                atomic_json(run/f'train_{trainer.step_count:04d}.json',report)
                status(state='training',seed=config.random_seed,step=trainer.step_count,summary=report['summary'])
            trainer.save_checkpoint(run/'final.pt',report['summary'])
            heldout,heldmeta=make_pairs('heldout',607,4)
            for t in heldout: store.put(t)
            test=evaluate(heldout,heldmeta,trainer,scaler)
            atomic_json(run/'heldout_final.json',test)
            row=dict(seed=config.random_seed,initial=initial['summary'],train=report['summary'],
                heldout=test['summary'],passed=report['summary']['passed'] and test['summary']['passed'])
            results.append(row)
            replay.close()
            status(state='seed_complete',**row)
        unchanged=hashlib.sha256(protected.read_bytes()).hexdigest()==digest
        if not unchanged: raise RuntimeError('real checkpoint changed externally')
        atomic_json(out/'RESULTS.json',dict(passed=all(r['passed'] for r in results),seeds=results,
            elapsed_seconds=time.time()-start,protected_checkpoint_unchanged=unchanged))
        status(state='complete',passed=all(r['passed'] for r in results))
    except Exception as error:
        status(state='failed',error=repr(error))
        raise
    finally: store.close()


if __name__=='__main__': main()
