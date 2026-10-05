"""Explicit-use multi-coin training core. Importing never reads data or trains."""
from dataclasses import dataclass,asdict
import copy
import hashlib
import json
import math
from pathlib import Path
import random
from typing import Callable
import torch
from torch.nn import functional as F
from .features import Standardizer
from .model import save_checkpoint
from .trial import Metrics,inspect,chunks


@dataclass(frozen=True)
class Coin:
    mint: str
    start: int
    end: int  # exclusive observed coverage end, including label-source coverage
    labels: int
    digest: str
    batches: Callable  # fresh chronological iterator of (x, targets, cumulative digest)


def prepare_source(source,fx,config):
    """Explicit preprocessing; no corpus selection, writes, or model updates.

    Caller verifies causal FX, source completeness and frozen cohort selection.
    Errors stop rather than replacing the coin. Only the opening gate excludes.
    """
    from .archive import select_one
    try:
        selected,_=select_one(iter([source]))
    except ValueError as exc:
        if str(exc)=='No eligible coin in earliest cohort':
            return None  # caller must record opening-gate exclusion
        raise
    tape,audit=inspect(selected.transactions,selected.graduation,fx,selected.coverage_end,config)
    return Coin(selected.coin['mint'],selected.graduation,selected.coverage_end,
                audit['labels'],audit['digest'],
                lambda:chunks(selected.transactions,selected.graduation,fx,tape,config))


@dataclass(frozen=True)
class Settings:
    max_epochs: int
    patience: int
    min_delta: float
    learning_rate: float = .001
    gradient_clip: float = 1.
    seed: int = 7

    def __post_init__(self):
        for k in ('max_epochs','patience'):
            if type(getattr(self,k)) is not int or getattr(self,k)<1:
                raise ValueError(f'{k} must be a positive integer')
        if not math.isfinite(self.min_delta) or self.min_delta<0:
            raise ValueError('Invalid min_delta')
        if any(not math.isfinite(v) or v<=0 for v in (self.learning_rate,self.gradient_clip)):
            raise ValueError('Invalid optimization settings')
        if type(self.seed) is not int:
            raise ValueError('Seed must be an integer')


def validate_splits(train,validation,test):
    all_coins=[*train,*validation,*test]
    if not train or not validation or not test:
        raise ValueError('Three nonempty frozen splits required')
    if len({c.mint for c in all_coins})!=len(all_coins):
        raise ValueError('Coin overlap/duplicate across splits')
    for c in all_coins:
        if c.end<=c.start or c.labels<0 or not c.digest:
            raise ValueError('Invalid coin metadata')
    if any(not any(c.labels for c in cs) for cs in (train,validation,test)):
        raise ValueError('Each split needs at least one scorable coin')
    for earlier,later in ((train,validation),(validation,test)):
        if max(c.end for c in earlier)>min(c.start for c in later):
            raise ValueError('Split coverage overlaps: purge full histories and label coverage at boundary')


def checked_batches(coin):
    n=0; final=None
    for x,y,digest in coin.batches():
        if x.ndim!=3 or x.shape[0]!=1 or x.shape[-1]!=9 or y.shape!=(x.shape[1],):
            raise ValueError('Invalid prepared batch shape')
        if y.dtype!=torch.long or not ((y==-100)|((y>=0)&(y<5))).all():
            raise ValueError('Invalid targets')
        if not torch.isfinite(x).all():
            raise ValueError('Nonfinite input')
        n+=int((y!=-100).sum()); final=digest
        yield x,y
    if final!=coin.digest or n!=coin.labels:
        raise ValueError('Coin stream changed or wrong label denominator')


def train_coin(model,optimizer,coin,clip):
    """One mean-loss gradient and one optimizer step per coin; bounded graphs."""
    model.train(); hidden=None
    optimizer.zero_grad(set_to_none=True)
    metrics=Metrics()
    for x,y in checked_batches(coin):
        logits,hidden,_=model(x,hidden)
        metrics.add(logits[0],y)
        if (y!=-100).any():
            loss=F.cross_entropy(logits[0],y,ignore_index=-100,reduction='sum')/coin.labels
            if not torch.isfinite(loss): raise ValueError('Nonfinite loss')
            loss.backward()
        hidden=hidden.detach()
    if not coin.labels: return metrics.report()
    torch.nn.utils.clip_grad_norm_(model.parameters(),clip,error_if_nonfinite=True)
    optimizer.step()
    if any(not torch.isfinite(p).all() for p in model.parameters()):
        raise ValueError('Nonfinite weights')
    return metrics.report()


def summarize(per_coin):
    scorable=[r for r in per_coin.values() if r['labels']]
    return dict(coins=len(per_coin),scorable_coins=len(scorable),unscorable_coins=len(per_coin)-len(scorable),per_coin=per_coin,
                coin_mean={k:sum(r[k] for r in scorable)/len(scorable) if scorable else None
                           for k in ('accuracy','cross_entropy','brier')})


@torch.no_grad()
def evaluate(model,coins):
    model.eval(); reports={}
    for coin in coins:
        hidden=None; metrics=Metrics()
        for x,y in checked_batches(coin):
            logits,hidden,_=model(x,hidden)
            metrics.add(logits[0],y)
        reports[coin.mint]=metrics.report()
    return summarize(reports)


def train_prior(coins):
    """Equal-coin empirical prior, trained ONLY on supplied training coins."""
    total=torch.zeros(5,dtype=torch.float64)
    for coin in coins:
        counts=torch.zeros(5,dtype=torch.float64)
        for _,y in checked_batches(coin):
            counts+=torch.bincount(y[y!=-100],minlength=5)
        if coin.labels: total+=counts/coin.labels
    n=sum(c.labels>0 for c in coins)
    if not n: raise ValueError('No scorable training coins')
    prior=total/n
    # Fixed numerical floor, not fitted on validation/test.
    prior=prior.clamp_min(1e-12); return prior/prior.sum()


@torch.no_grad()
def evaluate_prior(prior,coins):
    reports={}
    for coin in coins:
        metrics=Metrics()
        for _,y in checked_batches(coin):
            metrics.add(prior.log().expand(len(y),-1),y)
        reports[coin.mint]=metrics.report()
    return summarize(reports)


class Trainer:
    def __init__(self,model,settings):
        self.model=model; self.settings=settings
        self.optimizer=torch.optim.Adam(model.parameters(),lr=settings.learning_rate)
        self.fitted=False; self.tested=False

    def fit(self,train,validation,test,output,*,execute_training=False):
        if not execute_training:
            raise ValueError('Explicit execute_training=True required')
        if self.fitted: raise ValueError('Trainer already fitted; use a new explicit run')
        if next(self.model.parameters()).device.type!='cpu':
            raise ValueError('Initial trainer is CPU-only')
        validate_splits(train,validation,test)
        out=Path(output); out.mkdir(parents=True,exist_ok=False)
        self.output=out; self.test_coins=tuple(test)
        metadata=lambda cs:[dict(mint=c.mint,start=c.start,end=c.end,labels=c.labels,digest=c.digest) for c in cs]
        manifest=dict(status='training',settings=asdict(self.settings),train=metadata(train),validation=metadata(validation),test=metadata(test),
                      code_hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(__file__).parent.glob('*.py')},
                      weighting='One mean-loss update per coin; truncated graph per chunk; clip accumulated coin gradient',
                      initial_weights_sha256=hashlib.sha256(b''.join(p.detach().numpy().tobytes() for p in self.model.parameters())).hexdigest())
        def write(name,data):
            (out/name).write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')
        write('manifest.json',manifest)
        try:
            self.prior=train_prior(train)
            history=[]; best_loss=float('inf'); significant_best=float('inf'); bad=0
            rng=random.Random(self.settings.seed)
            for epoch in range(1,self.settings.max_epochs+1):
                ordered=list(train); rng.shuffle(ordered)
                training={}
                for number,c in enumerate(ordered,1):
                    write('progress.json',dict(stage='training',epoch=epoch,coin=number,total=len(ordered),mint=c.mint))
                    training[c.mint]=train_coin(self.model,self.optimizer,c,self.settings.gradient_clip)
                write('progress.json',dict(stage='validation',epoch=epoch))
                val=evaluate(self.model,validation)
                value=val['coin_mean']['cross_entropy']
                if not math.isfinite(value): raise ValueError('Nonfinite validation loss')
                if value<best_loss:
                    best_loss=value; best_epoch=epoch
                    best_model=copy.deepcopy(self.model.state_dict())
                    best_optimizer=copy.deepcopy(self.optimizer.state_dict())
                    save_checkpoint(out/'best.pt',self.model,Standardizer())
                    torch.save(best_optimizer,out/'best_optimizer.pt')
                if value<significant_best-self.settings.min_delta:
                    significant_best=value; bad=0
                else: bad+=1
                history.append(dict(epoch=epoch,order=[c.mint for c in ordered],training=summarize(training),validation=val))
                write('history.json',history)
                print(f'Epoch {epoch}: validation CE={value:.6f}, best epoch={best_epoch}, patience={bad}/{self.settings.patience}',flush=True)
                save_checkpoint(out/'latest.pt',self.model,Standardizer())
                torch.save(dict(optimizer=self.optimizer.state_dict(),epoch=epoch,shuffle_rng=rng.getstate()),out/'latest_training_state.pt')
                if bad>=self.settings.patience: break
            self.model.load_state_dict(best_model); self.optimizer.load_state_dict(best_optimizer)
            self.model.eval(); self.fitted=True
            manifest.update(status='complete',epochs=epoch,best_epoch=best_epoch,best_validation_loss=best_loss,
                            stop_reason='validation_patience' if bad>=self.settings.patience else 'max_epochs',
                            train_prior=self.prior.tolist(),test_evaluated=False)
            write('manifest.json',manifest)
            return manifest
        except BaseException as exc:
            manifest.update(status='failed',error=f'{type(exc).__name__}: {exc}')
            write('manifest.json',manifest); raise

    def evaluate_test_once(self,*,execute_evaluation=False):
        if not execute_evaluation or not self.fitted or self.tested:
            raise ValueError('Explicit final evaluation requires fitted, untested trainer')
        self.tested=True
        marker=self.output/'test_started.json'
        with marker.open('x') as f: json.dump({'status':'started'},f)
        result=dict(model=evaluate(self.model,self.test_coins),
                    training_prior_baseline=evaluate_prior(self.prior,self.test_coins))
        (self.output/'test_report.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
        path=self.output/'manifest.json'; manifest=json.loads(path.read_text())
        manifest['test_evaluated']=True
        path.write_text(json.dumps(manifest,indent=2)+'\n')
        return result
