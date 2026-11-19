"""One fixed quiet-aware GRU/MLP comparison; no CV or hyperparameter search."""
import argparse
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import time
import torch
from .quiet import SCHEMA,FEATURES,Forecast,prepare,prior,activity_prior,train_coin,evaluate
from .local_cohort import sources
from .run_trial import daily_rate


def write(path,data):
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n'); tmp.replace(path)


def fit(kind,splits,out,progress):
    out.mkdir(exist_ok=False)
    torch.manual_seed(7); model=Forecast(kind); opt=torch.optim.Adam(model.parameters(),lr=.001)
    rng=random.Random(7); best=float('inf'); significant=float('inf'); bad=0; history=[]
    for epoch in range(1,101):
        start=time.monotonic(); ordered=list(splits['train']); rng.shuffle(ordered)
        for number,coin in enumerate(ordered,1):
            progress(stage='training',model=kind,epoch=epoch,coin=number)
            train_coin(model,opt,coin)
        progress(stage='validation',model=kind,epoch=epoch)
        val=evaluate(model,splits['validation']); value=val['coin_mean']['weighted']['cross_entropy']
        if value<best:
            best=value; best_epoch=epoch
            saved=dict(schema=SCHEMA,features=FEATURES,kind=kind,epoch=epoch,weights=copy.deepcopy(model.state_dict()),optimizer=copy.deepcopy(opt.state_dict()))
            torch.save(saved,out/'best.pt')
        if value<significant-.001: significant=value; bad=0
        else: bad+=1
        history.append(dict(epoch=epoch,seconds=time.monotonic()-start,validation=val))
        write(out/'history.json',history)
        torch.save(dict(schema=SCHEMA,features=FEATURES,kind=kind,epoch=epoch,weights=model.state_dict(),optimizer=opt.state_dict(),shuffle_rng=rng.getstate()),out/'latest.pt')
        print(f'{kind} epoch {epoch}: weighted CE {value:.6f}, active CE {val["coin_mean"]["active"]["cross_entropy"]:.6f}; best {best_epoch}, patience {bad}/5, {history[-1]["seconds"]:.1f}s',flush=True)
        if bad>=5: break
    model.load_state_dict(saved['weights']); model.eval()
    write(out/'summary.json',dict(epochs=epoch,best_epoch=best_epoch,best_validation_ce=best,
          stop_reason='validation_patience' if bad>=5 else 'max_epochs',parameters=sum(p.numel() for p in model.parameters())))
    return model


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not args.execute: parser.error('--execute required')
    out=args.output.resolve(); out.mkdir(parents=True,exist_ok=False)
    with (out/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        status=dict(status='running',pid=os.getpid(),started=time.time())
        def progress(**fields):
            status.update(fields); write(out/'status.json',status)
        try:
            torch.set_num_threads(1)
            root=Path(__file__).resolve().parents[3]
            local=root/'alpha/generated/emerald_cohort_200_local'
            original=json.loads((local/'manifest.json').read_text())
            manifest=dict(schema=SCHEMA,features=FEATURES,heartbeat_seconds=60,horizon_seconds=300,
                active_weight=.8,quiet_weight=.2,chunk_seconds=60,max_chunk_swaps=2048,
                learning_rate=.001,hidden_size=32,seed=7,max_epochs=100,patience=5,min_delta=.001,
                interpretation='Exploratory reuse of previously evaluated test coins; no fresh out-of-sample claim',
                source_manifest_sha256=hashlib.sha256((local/'manifest.json').read_bytes()).hexdigest(),
                code_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(__file__).parent.glob('*.py')})
            write(out/'manifest.json',manifest)
            splits={}; audits={}; bytes_used=0
            for split in ('train','validation','test'):
                coins=[]; day=original['splits'][split]['day']; fx,_=daily_rate(local/f'fx_{day}.json',day)
                for number,(source,row) in enumerate(sources(local,split),1):
                    progress(stage='preparing',split=split,coin=number,mint=source.coin['mint'])
                    # Full copied-file identity plus per-record decoding checks, all local.
                    h=hashlib.sha256()
                    with (local/row['file']).open('rb') as f:
                        for block in iter(lambda:f.read(8*1024**2),b''): h.update(block)
                    if h.hexdigest()!=row['sha256']: raise ValueError('Local raw file hash mismatch')
                    coin=prepare(source.transactions,source.coin['mint'],source.graduation,source.coverage_end,fx,row['inspection'])
                    bytes_used+=sum(t.numel()*t.element_size() for t in (coin.x,coin.y,coin.kinds,coin.w))
                    if bytes_used>2*1024**3: raise MemoryError('RAM tensor cap 2 GiB exceeded')
                    coins.append(coin); audits[coin.mint]=dict(split=split,**coin.audit)
                    print(f'Prepared {split} {number}: {coin.audit["active_labels"]} active, {coin.audit["quiet_labels"]} quiet targets',flush=True)
                splits[split]=coins
            all_coins=[c for cs in splits.values() for c in cs]
            if len({c.mint for c in all_coins})!=len(all_coins): raise ValueError('Duplicate coin')
            for a,b in (('train','validation'),('validation','test')):
                if max(c.end for c in splits[a])>min(c.start for c in splits[b]): raise ValueError('Coverage overlap')
            write(out/'inspection.json',audits)
            const=prior(splits['train']); activity_const=activity_prior(splits['train'])
            manifest.update(training_prior=const.tolist(),activity_prior=activity_const.tolist(),tensor_bytes=bytes_used)
            write(out/'manifest.json',manifest)
            write(out/'validation_constant.json',evaluate(None,splits['validation'],const))
            write(out/'validation_activity_constant.json',evaluate(None,splits['validation'],activity_const))
            models={kind:fit(kind,splits,out/kind,progress) for kind in ('gru','mlp')}
            progress(stage='final_exploratory_evaluation')
            with (out/'evaluation_started.json').open('x') as f: json.dump({'time':time.time()},f)
            results={kind:evaluate(model,splits['test']) for kind,model in models.items()}
            results['constant']=evaluate(None,splits['test'],const)
            results['activity_constant']=evaluate(None,splits['test'],activity_const)
            write(out/'test_report.json',results)
            progress(status='complete',stage='complete',finished=time.time())
            print('Completed fixed GRU/MLP/constant comparison; no tuning or trading.',flush=True)
        except BaseException as exc:
            progress(status='blocked',error=f'{type(exc).__name__}: {exc}'); raise


if __name__=='__main__': main()
