"""One-coin offline training plumbing. No work or training on import."""
from array import array
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, asdict
import copy
import hashlib
import math
import torch
from torch.nn import functional as F
from .features import TrackedContext, Standardizer, is_zero_output_sell
from .model import HORIZON_SECONDS, return_bucket


@dataclass(frozen=True)
class TrialConfig:
    stale_seconds: int
    chunk_seconds: int
    max_chunk_swaps: int
    learning_rate: float
    gradient_clip: float
    seed: int
    max_price_bytes: int = 64 * 1024 * 1024

    def __post_init__(self):
        for name in ('chunk_seconds','max_chunk_swaps','max_price_bytes'):
            value = getattr(self,name)
            if type(value) is not int or value <= 0:
                raise ValueError(f'{name} must be an explicit positive integer')
        if type(self.stale_seconds) is not int or self.stale_seconds < 0 or type(self.seed) is not int:
            raise ValueError('Explicit nonnegative staleness and integer seed required')
        for value in (self.learning_rate,self.gradient_clip):
            if not isinstance(value,(int,float)) or not math.isfinite(value) or value <= 0:
                raise ValueError('Explicit positive learning rate and gradient clip required')


class PriceTape:
    def __init__(self, end, cap):
        self.times, self.prices = array('q'), array('d')
        self.end, self.cap = end, cap

    def append(self,t,p):
        if not math.isfinite(p) or p <= 0 or (self.times and t < self.times[-1]):
            raise ValueError('Invalid price tape')
        if (len(self.times)+1)*16 > self.cap:
            raise MemoryError('Price tape RAM cap exceeded; no disk spill')
        self.times.append(t); self.prices.append(p)

    def target(self,t,p,stale):
        if p is None:
            return None, 'unpriced_origin'
        deadline = t + HORIZON_SECONDS
        if deadline >= self.end:
            return None, 'outside_coverage'
        i = bisect_right(self.times,deadline)-1
        if i < 0 or deadline-self.times[i] > stale:
            return None, 'stale'
        return return_bucket(self.prices[i]/p-1), 'valid'


def prepared(factory, graduation, fx, scaler):
    tracked, digest = TrackedContext(graduation,fx), hashlib.sha256()
    previous_tx = None
    for swaps in factory():
        if not swaps:
            continue
        identity = {(s.signature,s.slot,s.transaction_index,s.timestamp) for s in swaps}
        if len(identity) != 1:
            raise ValueError('Expected one completed transaction')
        tx_key = (swaps[0].slot,swaps[0].transaction_index)
        if previous_tx is not None and tx_key <= previous_tx:
            raise ValueError('Duplicate or split transaction')
        previous_tx = tx_key
        encoded = []
        for swap in swaps:
            try:
                encoded.append(scaler.encode(tracked.update(swap)))
            except ValueError as exc:
                raise ValueError(f'{swap.signature} event {swap.event_index}: {exc}') from exc
            digest.update(repr(asdict(swap)).encode())
        last = swaps[-1]
        price = None if is_zero_output_sell(last) else last.quote_amount/last.token_amount
        yield torch.stack(encoded), last.timestamp, price, digest.hexdigest()


def inspect(factory,graduation,fx,end,config,*,allow_empty_labels=False):
    tape = PriceTape(end,config.max_price_bytes)
    swaps, transactions, digest = 0,0,None
    unpriced_transactions = 0
    input_examples = []
    for x,t,p,digest in prepared(factory,graduation,fx,Standardizer()):
        if t >= end or len(x)>config.max_chunk_swaps:
            raise ValueError('Transaction outside coverage or larger than configured chunk cap')
        if p is not None:
            tape.append(t,p)
        else:
            unpriced_transactions += 1
        swaps += len(x); transactions += 1
        if len(input_examples) < 3:
            input_examples.append(dict(timestamp=t,price_sol=p,transformed_final_swap=x[-1].tolist()))
    if not transactions:
        raise ValueError('Empty coin')
    diagnostics = {}
    for age in sorted({30,60,120,config.stale_seconds}):
        diagnostics[str(age)] = dict(Counter(tape.target(t,p,age)[1] for t,p in zip(tape.times,tape.prices)))
        if unpriced_transactions:
            diagnostics[str(age)]['unpriced_origin'] = unpriced_transactions
    buckets = Counter()
    label_examples = []
    for t,p in zip(tape.times,tape.prices):
        y,_ = tape.target(t,p,config.stale_seconds)
        if y is not None:
            buckets[y] += 1
            if len(label_examples) < 3:
                i = bisect_right(tape.times,t+HORIZON_SECONDS)-1
                label_examples.append(dict(timestamp=t,price_sol=p,deadline=t+HORIZON_SECONDS,
                                           endpoint_timestamp=tape.times[i],endpoint_price_sol=tape.prices[i],
                                           return_fraction=tape.prices[i]/p-1,bucket=y))
    if not sum(buckets.values()) and not allow_empty_labels:
        raise ValueError('No valid five-minute labels; stop, do not choose a different coin')
    return tape, dict(swaps=swaps,transactions=transactions,digest=digest,
                     unpriced_transactions=unpriced_transactions,
                     price_policy='zero-output-sell-held-mark-no-refresh-no-origin-v1',
                     labels=sum(buckets.values()),bucket_counts=dict(buckets),
                     input_examples=input_examples,label_examples=label_examples,
                     label_coverage_by_staleness=diagnostics,price_tape_bytes=len(tape.times)*16)


def chunks(factory,graduation,fx,tape,config):
    rows, targets, block, n = [],[],None,0
    digest = None
    for x,t,p,digest in prepared(factory,graduation,fx,Standardizer()):
        current = (t-graduation)//config.chunk_seconds
        if len(x)>config.max_chunk_swaps:
            raise MemoryError('Single transaction exceeds chunk cap; not split internally')
        if rows and (current != block or n+len(x)>config.max_chunk_swaps):
            yield torch.cat(rows)[None], torch.tensor(targets,dtype=torch.long), prior_digest
            rows,targets,n = [],[],0
        block=current
        y,_=tape.target(t,p,config.stale_seconds)
        rows.append(x); n+=len(x)
        targets.extend([-100]*(len(x)-1)+[y if y is not None else -100])
        prior_digest=digest
    if rows:
        yield torch.cat(rows)[None],torch.tensor(targets,dtype=torch.long),digest


class Metrics:
    def __init__(self):
        self.n,self.loss,self.brier=0,0.,0.
        self.confusion=torch.zeros(5,5,dtype=torch.long)

    def add(self,logits,y):
        good=y!=-100
        if not good.any(): return
        scores=logits[good].detach().cpu(); truth=y[good].cpu()
        self.n+=len(truth)
        self.loss+=F.cross_entropy(scores,truth,reduction='sum').item()
        self.brier+=((scores.softmax(-1)-F.one_hot(truth,5))**2).sum().item()
        for a,b in zip(truth,scores.argmax(-1)):
            self.confusion[a,b]+=1

    def report(self):
        return dict(labels=self.n,cross_entropy=self.loss/self.n if self.n else None,
                    brier=self.brier/self.n if self.n else None,
                    accuracy=self.confusion.diag().sum().item()/self.n if self.n else None,
                    confusion_true_rows_predicted_columns=self.confusion.tolist())


def train_and_replay(model,factory,graduation,fx,tape,inspection,config,*,optimizer=None,batch_factory=None):
    """Exactly one epoch, one coin. Two passes after inspection; CPU only.

    Loss contributions sum to the mean over the coin's valid endpoints. Adam
    still updates per chunk; this is not one equivalent full-coin gradient step.
    """
    if next(model.parameters()).device.type != 'cpu':
        raise ValueError('First-trial harness is CPU-only')
    baseline=copy.deepcopy(model).eval()
    if optimizer is None:
        optimizer=torch.optim.Adam(model.parameters(),lr=config.learning_rate)
    if batch_factory is None:
        batch_factory=lambda: chunks(factory,graduation,fx,tape,config)
    hidden=base_hidden=None
    before,online=Metrics(),Metrics()
    updates=0; digest=None
    model.train()
    for x,y,digest in batch_factory():
        with torch.no_grad():
            base_logits,base_hidden,_=baseline(x,base_hidden)
            before.add(base_logits[0],y)
        optimizer.zero_grad(set_to_none=True)
        logits,hidden,_=model(x,hidden)
        online.add(logits[0],y)
        if (y!=-100).any():
            loss=F.cross_entropy(logits[0],y,ignore_index=-100,reduction='sum')/inspection['labels']
            if not torch.isfinite(loss): raise ValueError('Nonfinite loss')
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(),config.gradient_clip,error_if_nonfinite=True)
            optimizer.step(); updates+=1
        hidden=hidden.detach()
    if digest!=inspection['digest'] or online.n!=inspection['labels']:
        raise ValueError('Training stream differs from inspected source')
    if any(not torch.isfinite(p).all() for p in model.parameters()):
        raise ValueError('Nonfinite model weights')
    model.eval(); hidden=None; after=Metrics()
    with torch.no_grad():
        for x,y,digest in batch_factory():
            logits,hidden,_=model(x,hidden)
            after.add(logits[0],y)
    if digest!=inspection['digest'] or after.n!=inspection['labels']:
        raise ValueError('Replay stream differs from inspected source')
    weight_change_l2 = sum((p.detach()-q.detach()).square().sum().item()
                           for p,q in zip(model.parameters(),baseline.parameters()))**0.5
    return dict(optimizer='Adam',updates=updates,weight_change_l2=weight_change_l2,
                before_frozen=before.report(),
                during_training=online.report(),after_frozen_in_sample=after.report(),
                interpretation='Same-coin fit check, NOT held-out predictive performance')
