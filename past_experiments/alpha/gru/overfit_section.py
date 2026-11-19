"""Bounded, fresh-weight prefix memorization diagnostic; no trading evaluation."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import torch
from torch.nn import functional as F
from .archive import convenient_first_day_candidates,select_one
from .features import Standardizer
from .model import AlphaGRU,save_checkpoint
from .trial import TrialConfig,inspect,prepared,Metrics
from .run_trial import write


def prefix(factory,graduation,fx,tape,config,seconds=60,max_swaps=512):
    rows=[]; labels=[]; times=[]; count=0
    for x,t,p,_ in prepared(factory,graduation,fx,Standardizer()):
        if t>=graduation+seconds or (max_swaps is not None and count+len(x)>max_swaps):
            break
        y,_=tape.target(t,p,config.stale_seconds)
        rows.append(x); times.append(t); count+=len(x)
        labels.extend([-100]*(len(x)-1)+[y if y is not None else -100])
    if not rows or not any(y!=-100 for y in labels):
        raise ValueError('No usable prefix; do not silently choose another section')
    return torch.cat(rows)[None],torch.tensor(labels,dtype=torch.long),times


def mixed_section(factory,graduation,fx,tape,config):
    records=[]; first=None; change=None; count=0
    for x,t,p,_ in prepared(factory,graduation,fx,Standardizer()):
        y,_=tape.target(t,p,config.stale_seconds)
        records.append((x,t,y)); count+=len(x)
        if count>8192:
            raise ValueError('No bounded mixed section found within 8192 swaps')
        if y is not None:
            if first is None: first=y
            elif y!=first and change is None: change=len(records)-1
        if change is not None and len(records)>=change+64:
            break
    if change is None:
        raise ValueError('No bucket transition found')
    start=max(0,change-64)
    selected=records[start:change+64]
    rows=[]; labels=[]; times=[]
    for x,t,y in selected:
        rows.append(x); times.append(t)
        labels.extend([-100]*(len(x)-1)+[y if y is not None else -100])
    warmup=torch.cat([r[0] for r in records[:start]])[None] if start else None
    return torch.cat(rows)[None],torch.tensor(labels,dtype=torch.long),times,warmup


def context(model,warmup):
    if warmup is None: return None
    with torch.no_grad():
        _,hidden,_=model(warmup,None)
    return hidden.detach()


def evaluate(model,x,y,warmup=None):
    model.eval()
    with torch.no_grad():
        logits,_,_=model(x,context(model,warmup))
        metrics=Metrics(); metrics.add(logits[0],y)
    return metrics.report()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-training',action='store_true')
    parser.add_argument('--mixed-boundary',action='store_true')
    parser.add_argument('--ten-minutes',action='store_true',help='Entire first 600 seconds, no swap-count truncation')
    args=parser.parse_args()
    if not args.execute_training:
        parser.error('--execute-training required')
    if args.mixed_boundary and args.ten_minutes:
        parser.error('Choose one section mode')
    root=Path(__file__).resolve().parents[1]
    prior=root/'generated/gru_trials/one_coin_20260918_v3'
    original=json.loads((prior/'manifest.json').read_text())
    name='one_coin_20260918_ten_minute_overfit' if args.ten_minutes else 'one_coin_20260918_mixed_overfit' if args.mixed_boundary else 'one_coin_20260918_prefix_overfit'
    out=root/'generated/gru_trials'/name
    out.mkdir(exist_ok=False)
    manifest=dict(status='preparing',mint=original['coin']['mint'],
                  section_rule='First 60 seconds from graduation, capped at 512 swaps at complete transaction boundaries; no outcome-based selection',
                  initialization='Fresh random model, seed 7; no previous weights loaded',
                  training='One update over the entire prefix per pass; full backpropagation within prefix; hidden state reset each pass',
                  loss='Mean cross entropy over valid prefix labels',
                  limits=dict(max_passes=2000,max_training_seconds=180,success_accuracy=.99,success_loss=.05,success_consecutive=10),
                  original_checkpoint_sha256=hashlib.sha256((prior/'trial.pt').read_bytes()).hexdigest(),
                  code_hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(__file__).parent.glob('*.py')})
    write(out/'manifest.json',manifest)
    if args.mixed_boundary:
        manifest['section_rule']='64 transactions preceding and 64 starting at first valid target-bucket change; outcome-aware diagnostic selection, NOT validation'
        manifest['training']='Replay preceding prefix under current weights without gradients each pass; detach warmup hidden state; full backpropagation across selected section only'
    if args.ten_minutes:
        manifest['section_rule']='All swaps in [graduation, graduation+600 seconds); no swap cap, no outcome-based selection; five-minute labels use later price tape'
    try:
        source=next(s for s in convenient_first_day_candidates() if s.coin['mint']==manifest['mint'])
        select_one(iter([source]))
        config=TrialConfig(**original['config'])
        fx=original['fx']['usd_per_quote']
        torch.set_num_threads(1); torch.manual_seed(7)
        tape,audit=inspect(source.transactions,source.graduation,fx,source.coverage_end,config)
        if audit['digest']!=original['inspection']['digest']:
            raise ValueError('Source differs from original trial')
        warmup=None
        if args.mixed_boundary:
            x,y,times,warmup=mixed_section(source.transactions,source.graduation,fx,tape,config)
        elif args.ten_minutes:
            x,y,times=prefix(source.transactions,source.graduation,fx,tape,config,seconds=600,max_swaps=None)
        else:
            x,y,times=prefix(source.transactions,source.graduation,fx,tape,config)
        counts=torch.bincount(y[y!=-100],minlength=5).tolist()
        model=AlphaGRU(); optimizer=torch.optim.Adam(model.parameters(),lr=config.learning_rate)
        initial=evaluate(model,x,y,warmup)
        manifest.update(status='training',rows=x.shape[1],transactions=len(times),first_timestamp=times[0],last_timestamp=times[-1],
                        bucket_counts=counts,initial=initial,learning_rate=config.learning_rate,gradient_clip=config.gradient_clip,
                        warmup_swaps=0 if warmup is None else warmup.shape[1],
                        feature_sha256=hashlib.sha256(x.numpy().tobytes()).hexdigest(),target_sha256=hashlib.sha256(y.numpy().tobytes()).hexdigest())
        write(out/'manifest.json',manifest)
        print(f'Prefix: {x.shape[1]} swaps, {times[-1]-source.graduation}s from graduation, bucket counts {counts}',flush=True)
        history=[]; best=float('inf'); consecutive=0; start=time.monotonic()
        for epoch in range(1,2001):
            model.train(); optimizer.zero_grad(set_to_none=True)
            logits,_,_=model(x,context(model,warmup))
            loss=F.cross_entropy(logits[0],y,ignore_index=-100)
            if not torch.isfinite(loss): raise ValueError('Nonfinite loss')
            loss.backward()
            norm=torch.nn.utils.clip_grad_norm_(model.parameters(),config.gradient_clip,error_if_nonfinite=True)
            optimizer.step()
            score=evaluate(model,x,y,warmup)
            row=dict(pass_number=epoch,gradient_norm=float(norm),**score)
            history.append(row)
            if score['cross_entropy']<best:
                best=score['cross_entropy']; manifest['best_pass']=epoch
                save_checkpoint(out/'best.pt',model,Standardizer())
            consecutive=consecutive+1 if score['accuracy']>=.99 and score['cross_entropy']<=.05 else 0
            stop='success' if consecutive>=10 else 'time_limit' if time.monotonic()-start>=180 else 'pass_limit' if epoch==2000 else None
            if epoch==1 or epoch%100==0 or stop:
                print(f'Pass {epoch}: accuracy {score["accuracy"]:.2%}, loss {score["cross_entropy"]:.6f}',flush=True)
                write(out/'history.json',history)
                manifest.update(completed_passes=epoch,latest=score)
                write(out/'manifest.json',manifest)
            if stop:
                break
        save_checkpoint(out/'final.pt',model,Standardizer())
        assert hashlib.sha256((prior/'trial.pt').read_bytes()).hexdigest()==manifest['original_checkpoint_sha256']
        manifest.update(status='complete',stop_reason=stop,training_seconds=time.monotonic()-start,
                        best_loss=best,success_criterion_met=stop=='success')
        write(out/'manifest.json',manifest)
    except BaseException as exc:
        manifest.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        write(out/'manifest.json',manifest)
        raise


if __name__=='__main__':
    main()
