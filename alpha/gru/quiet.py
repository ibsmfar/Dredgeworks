"""Versioned quiet-time experiment. Old nine-feature model and targets unchanged."""
from bisect import bisect_right
from dataclasses import asdict,dataclass
import hashlib
import math
import torch
from torch import nn
from torch.nn import functional as F
from .contract import FEATURES as OLD_FEATURES
from .features import TrackedContext,transform,is_zero_output_sell
from .model import return_bucket
from core.ml.quiet_features import Context, events, group_shares, weights, Coin, prepare

SCHEMA='alpha-quiet-v1-eleven-features'
FEATURES=(*OLD_FEATURES,'is_trade','price_age_seconds_log1p')


class Forecast(nn.Module):
    def __init__(self,kind):
        super().__init__(); self.kind=kind
        if kind=='gru': self.body=nn.GRU(len(FEATURES),32,batch_first=True)
        elif kind=='mlp': self.body=nn.Sequential(nn.Linear(len(FEATURES),32),nn.ReLU())
        else: raise ValueError('Unknown model')
        self.head=nn.Linear(32,5)

    def forward(self,x,hidden=None):
        if self.kind=='gru': z,hidden=self.body(x,hidden)
        else: z=self.body(x); hidden=None
        return self.head(z)[0],hidden


def prior(coins):
    result=torch.zeros(5,dtype=torch.float64)
    for c in coins:
        good=c.y!=-100
        result+=torch.bincount(c.y[good],weights=c.w[good].double(),minlength=5)
    result=(result/len(coins)).clamp_min(1e-12)
    return result/result.sum()


def activity_prior(coins):
    """Stronger trivial baseline: training-only frequencies by active/quiet origin."""
    result=[]
    for k in (0,1):
        proportions=[]
        for c in coins:
            y=c.y[(c.y!=-100)&(c.kinds==k)]
            if len(y): proportions.append(torch.bincount(y,minlength=5).double()/len(y))
        p=torch.stack(proportions).mean(0).clamp_min(1e-12) if proportions else prior(coins)
        result.append(p/p.sum())
    return torch.stack(result)


class Scores:
    def __init__(self):
        self.groups={k:dict(n=0,loss=0.,brier=0.,confusion=torch.zeros(5,5,dtype=torch.long)) for k in (0,1)}

    def add(self,logits,y,kinds):
        for k,r in self.groups.items():
            mask=(y!=-100)&(kinds==k)
            if not mask.any(): continue
            z=logits[mask].detach(); truth=y[mask]; r['n']+=len(truth)
            r['loss']+=F.cross_entropy(z,truth,reduction='sum').item()
            r['brier']+=((z.softmax(-1)-F.one_hot(truth,5))**2).sum().item()
            r['confusion']+=torch.bincount(truth*5+z.argmax(-1),minlength=25).reshape(5,5)

    def report(self):
        result={}; shares=group_shares(*(self.groups[k]['n'] for k in (0,1)))
        weighted={m:0. for m in ('cross_entropy','brier','accuracy')}
        for k,label in ((0,'active'),(1,'quiet')):
            r=self.groups[k]; n=r['n']
            values=dict(labels=n,cross_entropy=r['loss']/n if n else None,brier=r['brier']/n if n else None,
                        accuracy=r['confusion'].diag().sum().item()/n if n else None,
                        confusion=r['confusion'].tolist())
            result[label]=values
            if n:
                for m in weighted: weighted[m]+=shares[k]*values[m]
        result['weighted']=weighted
        return result


def train_coin(model,opt,coin):
    model.train(); opt.zero_grad(set_to_none=True); hidden=None
    for x,y,k,w in coin.batches():
        logits,hidden=model(x,hidden)
        if (w>0).any():
            loss=(F.cross_entropy(logits,y,ignore_index=-100,reduction='none')*w).sum()
            if not torch.isfinite(loss): raise ValueError('Nonfinite loss')
            loss.backward()
        if hidden is not None: hidden=hidden.detach()
    nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True); opt.step()


@torch.no_grad()
def evaluate(model,coins,constant=None):
    if model is not None: model.eval()
    rows={}
    for c in coins:
        hidden=None; scores=Scores()
        for x,y,k,_ in c.batches():
            if constant is not None:
                logits=constant.log().expand(len(y),-1) if constant.ndim==1 else constant[k.clamp_min(0)].log()
            else: logits,hidden=model(x,hidden)
            scores.add(logits,y,k)
        rows[c.mint]=scores.report()
    means={}
    for group in ('weighted','active','quiet'):
        eligible=[r[group] for r in rows.values() if group=='weighted' or r[group]['labels']]
        means[group]={m:sum(r[m] for r in eligible)/len(eligible) if eligible else None for m in ('cross_entropy','brier','accuracy')}
        means[group]['coins']=len(eligible)
    return dict(coin_mean=means,per_coin=rows)
