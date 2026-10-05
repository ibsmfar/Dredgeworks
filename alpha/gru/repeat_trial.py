"""Explicitly authorized 20 additional sequential epochs on the same trial coin."""
import hashlib
import json
from pathlib import Path
import time
import torch
from .archive import convenient_first_day_candidates,select_one
from .model import load_checkpoint,save_checkpoint
from .trial import TrialConfig,inspect,chunks,train_and_replay
from .run_trial import write


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-training',action='store_true')
    args=parser.parse_args()
    if not args.execute_training:
        parser.error('Explicit --execute-training required')
    root=Path(__file__).resolve().parents[1]
    previous=root/'generated/gru_trials/one_coin_20260918_v3'
    original=json.loads((previous/'manifest.json').read_text())
    if original['status']!='complete':
        raise ValueError('Starting trial incomplete')
    out=root/'generated/gru_trials/one_coin_20260918_repeat20'
    out.mkdir(exist_ok=False)
    manifest=dict(status='preparing',mint=original['coin']['mint'],additional_epochs=20,
                  start_checkpoint=str(previous/'trial.pt'),
                  start_sha256=hashlib.sha256((previous/'trial.pt').read_bytes()).hexdigest(),
                  config=original['config'],
                  optimizer='Fresh Adam at start because original checkpoint omitted optimizer state; retained across all 20 passes',
                  evaluation='Frozen replay of same training coin after each pass; not held-out',
                  code_hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(__file__).parent.glob('*.py')})
    write(out/'manifest.json',manifest)
    try:
        source=next(s for s in convenient_first_day_candidates() if s.coin['mint']==manifest['mint'])
        selected,skipped=select_one(iter([source]))
        assert selected is source and not skipped
        config=TrialConfig(**original['config'])
        fx=original['fx']['usd_per_quote']
        torch.set_num_threads(1)
        torch.manual_seed(config.seed)
        tape,audit=inspect(source.transactions,source.graduation,fx,source.coverage_end,config)
        for key in ('digest','swaps','transactions','labels','bucket_counts'):
            old=original['inspection'][key]
            new=audit[key]
            if json.dumps(old,sort_keys=True)!=json.dumps(new,sort_keys=True):
                # JSON converts integer bucket keys to strings.
                if json.loads(json.dumps(old))!=json.loads(json.dumps(new)):
                    raise ValueError(f'Source differs from original: {key}')
        # Cache only prepared numeric tensors in RAM, never raw transactions or a DB.
        batches=[]; cache_bytes=0
        for batch in chunks(source.transactions,source.graduation,fx,tape,config):
            x,y,digest=batch
            cache_bytes+=x.numel()*x.element_size()+y.numel()*y.element_size()
            if cache_bytes>64*1024*1024:
                raise MemoryError('Prepared tensor cache exceeds 64 MiB; no disk spill')
            batches.append(batch)
        if not batches or batches[-1][2]!=audit['digest']:
            raise ValueError('Prepared cache source mismatch')
        model,scaler=load_checkpoint(previous/'trial.pt')
        optimizer=torch.optim.Adam(model.parameters(),lr=config.learning_rate)
        manifest.update(status='training',inspection=audit,prepared_cache_bytes=cache_bytes)
        write(out/'manifest.json',manifest)
        print(f"Ready: {audit['swaps']} swaps, {audit['labels']} targets, {cache_bytes} bytes of numeric tensors in RAM",flush=True)
        reports=[]; best_loss=float('inf'); best_pass=None
        for epoch in range(1,21):
            start=time.monotonic()
            report=train_and_replay(model,source.transactions,source.graduation,fx,tape,audit,config,
                                    optimizer=optimizer,batch_factory=lambda:iter(batches))
            report.update(additional_pass=epoch,total_training_passes=epoch+1,seconds=time.monotonic()-start)
            reports.append(report)
            save_checkpoint(out/f'pass_{epoch:02d}.pt',model,scaler)
            write(out/'reports.json',reports)
            loss=report['after_frozen_in_sample']['cross_entropy']
            if loss<best_loss:
                best_loss,best_pass=loss,epoch
            manifest.update(completed_passes=epoch,best_additional_pass=best_pass)
            write(out/'manifest.json',manifest)
            accuracy=report['after_frozen_in_sample']['accuracy']
            print(f'Pass {epoch:02d}/20: frozen accuracy {accuracy:.2%}, probability loss {loss:.6f}, {report["seconds"]:.1f}s',flush=True)
        torch.save(optimizer.state_dict(),out/'optimizer_final.pt')
        manifest['status']='complete'
        write(out/'manifest.json',manifest)
    except BaseException as exc:
        manifest.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        write(out/'manifest.json',manifest)
        raise


if __name__=='__main__':
    main()
