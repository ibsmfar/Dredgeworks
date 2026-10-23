"""Causal transaction features, matching frozen float32 transforms; no Torch.

Only transaction-end predictions. Quiet rows are not entry signals. Price/volume
windows use (t-window,t], with the same first-swap fallback as frozen preparation.
"""
from collections import deque
from dataclasses import dataclass
import math
import numpy as np

@dataclass(frozen=True)
class Swap:
    buy: bool
    quote_amount: float
    token_amount: float
    quote_reserve_after: float

F = lambda x: float(np.float32(x))

class Features:
    def __init__(self, graduation, quote_usd):
        if not math.isfinite(quote_usd) or quote_usd <= 0: raise ValueError('Invalid FX')
        self.graduation, self.fx = graduation, quote_usd
        self.volume = 0.
        self.first = self.price = self.high = self.price_time = None
        self.last_t = self.last_order = None
        self.first_log = self.anchor = None
        self.trades = deque()
        self.swaps = deque()
        self.ds = self.ds2 = self.dn = 0.
        self.delta_anchor = (0.,0.,0.)

    def update(self, t, order, swaps):
        if not swaps or t < self.graduation or (self.last_t is not None and t < self.last_t):
            raise ValueError('Missing swaps or reversed time')
        if self.last_order is not None and order <= self.last_order: raise ValueError('Duplicate/reversed order')
        prior_log = F(math.log(self.price/self.first)) if self.price is not None else None
        size = net = 0.
        for s in swaps:
            if any(not math.isfinite(v) or v < 0 for v in (s.quote_amount,s.token_amount,s.quote_reserve_after)):
                raise ValueError('Invalid swap amount')
            zero = not s.buy and s.token_amount > 0 and s.quote_amount == 0
            if not zero and (s.quote_amount <= 0 or s.token_amount <= 0): raise ValueError('Unresolved price')
            if zero and self.price is None: raise ValueError('No initial price')
            p = self.price if zero else s.quote_amount/s.token_amount
            self.first = p if self.first is None else self.first
            self.high = max(self.high or p, p)
            usd = s.quote_amount*self.fx
            self.volume += usd; size += usd; net += usd if s.buy else -usd
            # Training rolling sums reconstruct amounts from float32 log amounts.
            q = math.expm1(F(math.log1p(usd)))
            self.swaps.append((t,q,q if s.buy else 0.))
            if not zero: self.price, self.price_time = p,t
            if self.first_log is None: self.first_log = F(math.log(p/self.first))
        logp = F(math.log(self.price/self.first))
        prior = [r for r in self.trades if r[0] > t-120]
        mean = sum(r[2] for r in prior)/len(prior) if prior else 0
        delta = 0. if prior_log is None else logp-prior_log
        has_delta = prior_log is not None
        self.ds += delta; self.ds2 += delta*delta; self.dn += int(has_delta)
        self.trades.append((t,logp,size,delta,has_delta,self.ds,self.ds2,self.dn))
        while self.trades and self.trades[0][0] <= t-300:
            expired = self.trades.popleft()
            self.anchor = expired[1]; self.delta_anchor = expired[5:8]
        while self.swaps and self.swaps[0][0] <= t-150: self.swaps.popleft()
        returns=[]
        for w in (30,120,300):
            marks=[r[1] for r in self.trades if r[0] <= t-w]
            anchor=marks[-1] if marks else (self.anchor if self.anchor is not None else self.first_log)
            returns.append(F(logp-anchor))
        volumes=[]
        for w in (30,120):
            rows=[r for r in self.swaps if r[0]>t-w]
            total=sum(r[1] for r in rows); buy=sum(r[2] for r in rows)
            volumes.extend((F(math.log1p(total)),F(buy/total if total>1e-9 else .5)))
        counts=[F(math.log1p(sum(r[0]>t-w for r in self.trades))) for w in (30,120)]
        prior_sums=[r[5:8] for r in self.trades if r[0]<=t-120]
        ps,ps2,pn=prior_sums[-1] if prior_sums else self.delta_anchor
        count=self.dn-pn
        mean_delta=(self.ds-ps)/count if count else 0.
        variance=(self.ds2-ps2)/count-mean_delta**2 if count else 0.
        vol=F(math.sqrt(max(variance,0.)))
        recent=sum(r[1] for r in self.swaps if r[0]>t-30)
        previous=sum(r[1] for r in self.swaps if t-150<r[0]<=t-30)
        nc=sum(r[0]>t-30 for r in self.trades); oc=sum(t-150<r[0]<=t-30 for r in self.trades)
        row=[math.copysign(math.log1p(abs(net)),net),F(delta),math.log1p(0 if self.last_t is None else t-self.last_t),
             F(math.log1p(swaps[-1].quote_reserve_after*self.fx)),F((t-self.graduation)/43200),F(math.log1p(self.volume)),
             logp,F(self.price/self.high-1),1.,F(math.log1p(t-self.price_time)),*returns,*volumes,*counts,vol,
             F(math.log1p(size/mean)) if mean>1e-9 else float('nan'),
             F(math.log1p(recent*4/previous)) if previous>1e-9 else float('nan'),
             F(math.log1p(nc*4/oc)) if oc else float('nan'),float(not prior)]
        self.last_t,self.last_order=t,order
        assert len(row)==24
        return np.asarray(row,np.float32), not (not swaps[-1].buy and swaps[-1].quote_amount==0)
