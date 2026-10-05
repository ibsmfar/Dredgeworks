"""Exactly 500 additional updates on the authorized ten-minute section."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import torch
from torch.nn import functional as F
from .archive import convenient_first_day_candidates,select_one
from .features import Standardizer
from .model import load_checkpoint,save_checkpoint
from .trial import TrialConfig,inspect
from .overfit_section import prefix,evaluate
from .run_trial import write


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-training',action='store_true')
    if not parser.parse_args().execute_training:
        parser.error('--execute-training required')
    root=Path(__file__).resolve().parents[1]/'generated/gru_trials'
    prior=root/'one_coin_20260918_ten_minute_overfit'
    original=json.loads((root/'one_coin_20260918_v3/manifest.json').read_text())
    previous=json.loads((prior/'manifest.json').read_text())
    if previous['status']!='complete' or previous['completed_passes']!=104:
        raise ValueError('Unexpected starting trial')
    out=root/'one_coin_20260918_ten_minute_plus500'
    out.mkdir(exist_ok=False)
    manifest=dict(status='preparing',mint=previous['mint'],additional_passes=500,prior_passes=104,
                  checkpoint=str(prior/'final.pt'),checkpoint_sha256=hashlib.sha256((prior/'final.pt').read_bytes()).hexdigest(),
                  optimizer='Fresh Adam because previous optimizer state was not saved; retained for all 500 updates',
                  stopping='Exactly 500 passes, no time or early-success cutoff; numerical/data errors stop',
                  config=original['config'],
                  code_hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(__file__).parent.glob('*.py')})
    write(out/'manifest.json',manifest)
    try:
        source=next(s for s in convenient_first_day_candidates() if s.coin['mint']==manifest['mint'])
        select_one(iter([source]))
        config=TrialConfig(**original['config']); fx=original['fx']['usd_per_quote']
        torch.set_num_threads(1); torch.manual_seed(config.seed)
        tape,audit=inspect(source.transactions,source.graduation,fx,source.coverage_end,config)
        if audit['digest']!=original['inspection']['digest']:
            raise ValueError('Source changed')
        x,y,times=prefix(source.transactions,source.graduation,fx,tape,config,seconds=600,max_swaps=None)
        for key,value in [('feature_sha256',hashlib.sha256(x.numpy().tobytes()).hexdigest()),
                          ('target_sha256',hashlib.sha256(y.numpy().tobytes()).hexdigest())]:
            if value!=previous[key]: raise ValueError(f'Mismatch: {key}')
            manifest[key]=value
        model,scaler=load_checkpoint(prior/'final.pt')
        initial=evaluate(model,x,y)
        if abs(initial['cross_entropy']-previous['latest']['cross_entropy'])>1e-7:
            raise ValueError('Checkpoint replay differs from prior result')
        optimizer=torch.optim.Adam(model.parameters(),lr=config.learning_rate)
        manifest.update(status='training',initial=initial,rows=x.shape[1],bucket_counts=previous['bucket_counts'])
        write(out/'manifest.json',manifest)
        print(f'Starting from {initial["accuracy"]:.2%} accuracy, loss {initial["cross_entropy"]:.6f}',flush=True)
        best_loss=initial['cross_entropy']; best_accuracy=initial['accuracy']
        save_checkpoint(out/'best_loss.pt',model,scaler)
        save_checkpoint(out/'best_accuracy.pt',model,scaler)
        manifest.update(best_loss_pass=0,best_accuracy_pass=0)
        history=[]; start=time.monotonic()
        for epoch in range(1,501):
            model.train(); optimizer.zero_grad(set_to_none=True)
            logits,_,_=model(x,None)
            loss=F.cross_entropy(logits[0],y,ignore_index=-100)
            if not torch.isfinite(loss): raise ValueError('Nonfinite loss')
            loss.backward()
            norm=torch.nn.utils.clip_grad_norm_(model.parameters(),config.gradient_clip,error_if_nonfinite=True)
            optimizer.step()
            score=evaluate(model,x,y)
            history.append(dict(additional_pass=epoch,total_passes=epoch+104,gradient_norm=float(norm),**score))
            if score['cross_entropy']<best_loss:
                best_loss=score['cross_entropy']; manifest['best_loss_pass']=epoch
                save_checkpoint(out/'best_loss.pt',model,scaler)
                torch.save(optimizer.state_dict(),out/'best_loss_optimizer.pt')
            if score['accuracy']>best_accuracy:
                best_accuracy=score['accuracy']; manifest['best_accuracy_pass']=epoch
                save_checkpoint(out/'best_accuracy.pt',model,scaler)
                torch.save(optimizer.state_dict(),out/'best_accuracy_optimizer.pt')
            if epoch==1 or epoch%25==0:
                write(out/'history.json',history)
                save_checkpoint(out/'latest.pt',model,scaler)
                torch.save(optimizer.state_dict(),out/'latest_optimizer.pt')
                manifest.update(completed_additional_passes=epoch,latest=score,best_loss=best_loss,best_accuracy=best_accuracy,
                                training_seconds=time.monotonic()-start)
                write(out/'manifest.json',manifest)
                print(f'Additional pass {epoch}/500: accuracy {score["accuracy"]:.2%}, loss {score["cross_entropy"]:.6f}',flush=True)
        save_checkpoint(out/'final.pt',model,scaler)
        torch.save(optimizer.state_dict(),out/'final_optimizer.pt')
        if hashlib.sha256((prior/'final.pt').read_bytes()).hexdigest()!=manifest['checkpoint_sha256']:
            raise ValueError('Starting checkpoint changed')
        manifest.update(status='complete',total_passes=604)
        write(out/'manifest.json',manifest)
    except BaseException as exc:
        manifest.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        write(out/'manifest.json',manifest)
        raise


if __name__=='__main__':
    main()
