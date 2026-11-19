"""Explicit offline experiment. RAM-only prepared tensors; no transaction database."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import torch
from .archive import CoinSource,helpers
from .cohort_preflight import index_policy,reference
from .trial import TrialConfig,inspect,chunks
from .multicoin import Coin,Settings,Trainer,checked_batches,validate_splits,evaluate_prior
from .model import AlphaGRU
from .run_trial import write


def verify_inspection(audit,saved):
    # JSON round-trips integer bucket keys as strings; compare persisted forms.
    if json.loads(json.dumps(audit,allow_nan=False))!=saved:
        raise ValueError('Inspection changed since preflight')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-training',action='store_true')
    parser.add_argument('--local-cohort',type=Path,help='Verified local cohort folder; no external archive access')
    parser.add_argument('--output',type=Path,help='New experiment directory; existing training weights never overwritten')
    args=parser.parse_args()
    if not args.execute_training: parser.error('--execute-training required')
    s=helpers(); root=args.output or s.HERE/'generated/multicoin_100_50_50_run_v1'
    root.mkdir(parents=True,exist_ok=True)
    with (root/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        status=dict(status='preparing',pid=os.getpid(),tensor_bytes=0)
        def update(**values):
            status.update(values); write(root/'status.json',status)
        if (root/'training').exists():
            raise ValueError('Training directory exists: inspect before continuing; never overwrite/retrain silently')
        update()
        try:
            torch.set_num_threads(1); torch.manual_seed(7)
            pre=args.local_cohort or s.HERE/'generated/multicoin_100_50_50_preflight_v2'
            report=json.loads((pre/('source_preflight.json' if args.local_cohort else 'status.json')).read_text())
            if report['status']!='passed': raise ValueError('Cohort preflight not passed')
            cfg=TrialConfig(**json.loads((s.HERE/'gru/one_coin_trial_2026-09-18.json').read_text()))
            splits={}; audits={}
            for name in ('train','validation','test'):
                rows=report['splits'][name]; day=rows['day']
                if args.local_cohort:
                    from .local_cohort import sources
                    from .run_trial import daily_rate
                    fx,_=daily_rate(pre/f'fx_{day}.json',day)
                    local={source.coin['mint']:source for source,_ in sources(pre,name)}
                else: fx,_=reference(day,pre)
                indices={}; coins=[]
                for number,row in enumerate(rows['coins'],1):
                    update(split=name,coin=number,mint=row['coin']['mint'])
                    locations={}
                    for w in row['windows']:
                        if args.local_cohort: continue
                        policy=w['policy_version']
                        if policy not in indices: indices[policy]=index_policy(day,policy,pre)
                        locations[w['id']]=indices[policy].get(w['id'],[])
                    source=local[row['coin']['mint']] if args.local_cohort else CoinSource(day,row['coin'],row['windows'],locations)
                    tape,audit=inspect(source.transactions,source.graduation,fx,source.coverage_end,cfg,allow_empty_labels=True)
                    verify_inspection(audit,row['inspection'])
                    batches=[]
                    for batch in chunks(source.transactions,source.graduation,fx,tape,cfg):
                        x,y,_=batch
                        status['tensor_bytes']+=x.numel()*x.element_size()+y.numel()*y.element_size()
                        if status['tensor_bytes']>2*1024**3: raise MemoryError('Prepared tensor RAM exceeds 2 GiB cap; no automatic disk spill')
                        batches.append(batch)
                    coin=Coin(source.coin['mint'],source.graduation,source.coverage_end,
                              audit['labels'],audit['digest'],lambda batches=batches:iter(batches))
                    for _ in checked_batches(coin): pass
                    coins.append(coin); audits[coin.mint]=audit
                    print(f'Prepared {name} {number}/{len(rows["coins"])}: {audit["swaps"]} swaps, {audit["labels"]} labels; RAM tensors {status["tensor_bytes"]/1e6:.1f} MB',flush=True)
                splits[name]=coins
            validate_splits(splits['train'],splits['validation'],splits['test'])
            write(root/'inspection.json',audits)
            trainer=Trainer(AlphaGRU(),Settings(max_epochs=100,patience=5,min_delta=.001))
            update(status='training')
            manifest=trainer.fit(splits['train'],splits['validation'],splits['test'],root/'training',execute_training=True)
            # No tuning follows this final evaluation. Baseline is fit on training only.
            update(status='final_evaluation',best_epoch=manifest['best_epoch'])
            write(root/'validation_prior.json',evaluate_prior(trainer.prior,splits['validation']))
            trainer.evaluate_test_once(execute_evaluation=True)
            update(status='complete',epochs=manifest['epochs'],best_epoch=manifest['best_epoch'])
            print('Experiment complete; results saved; no trades executed.',flush=True)
        except BaseException as exc:
            update(status='blocked',error=f'{type(exc).__name__}: {exc}')
            raise


if __name__=='__main__': main()
