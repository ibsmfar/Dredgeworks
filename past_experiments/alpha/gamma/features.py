"""Causal transaction-atomic dollar bars; no labels or archive dependencies."""
import math
import numpy as np

NAMES = ['bar_return_log','bar_range_log','bar_close_position','bar_usd','bar_buy_share',
         'bar_transactions','bar_seconds','coin_age_seconds','return_since_start_log',
         'lifetime_drawdown','available_bars','price_age_seconds']
for n in (5,10):
    NAMES += [f'{key}_{n}bars' for key in ('history_fraction','return_log','return_std','drawdown',
                                         'seconds','usd_per_second','transactions_per_second','buy_share')]
NAMES += ['return_recent5_minus_prior5','log_volume_rate_recent5_minus_prior5',
          'log_transaction_rate_recent5_minus_prior5','buy_share_recent5_minus_prior5']

class Bars:
    def __init__(self, start, fx, threshold=1000.):
        self.start=start; self.fx=fx; self.threshold=threshold
        self.previous=None; self.first=None; self.high=None; self.price_time=None
        self.order=None; self.last_time=start; self.closed=[]; self.pending=None

    def update(self, tx):
        assert tx and len({(s['signature'],s['slot'],s['transaction_index'],s['timestamp']) for s in tx})==1
        t=tx[0]['timestamp']; order=(tx[0]['slot'],tx[0]['transaction_index'])
        assert t>=self.last_time and (self.order is None or order>self.order)
        before=self.previous; previous_time=self.last_time
        if self.pending is None:
            self.pending=dict(open=before,high=-math.inf,low=math.inf,usd=0.,buy=0.,transactions=0,
                              start=self.closed[-1]['end'] if self.closed else self.start)
        b=self.pending; net=0.
        for j,s in enumerate(tx):
            assert j==0 or s['event_index']>tx[j-1]['event_index']
            q=s['quote_amount']; tokens=s['token_amount']; assert q>=0 and tokens>0
            usd=q*self.fx; b['usd']+=usd; b['buy']+=usd*bool(s['buy']); net+=usd*(1 if s['buy'] else -1)
            if q>0:
                price=q/tokens; self.price_time=t
            else:
                assert not s['buy'] and self.previous is not None
                price=self.previous
            self.previous=price
            if self.first is None:self.first=price
            self.high=max(self.high or price,price)
            if b['open'] is None:b['open']=price
            b['high']=max(b['high'],price,b['open']);b['low']=min(b['low'],price,b['open'])
        b['transactions']+=1;b['close']=self.previous;b['end']=t
        self.order=order;self.last_time=t
        meta=dict(age=t-self.start,price_log=math.log(self.previous/self.first),net=net,
                  tx_return=math.log(self.previous/before) if before is not None else 0.,
                  tx_gap=t-previous_time if before is not None else 0,
                  scorable=tx[-1]['quote_amount']>0,multi=len(tx)>1)
        if b['usd']<self.threshold:return None,meta
        b['return']=math.log(b['close']/b['open']);self.closed.append(b.copy());self.pending=None
        flat=b['high']==b['low']
        f=[b['return'],math.log(b['high']/b['low']),
           (b['close']-b['low'])/(b['high']-b['low']) if not flat else .5,
           b['usd'],b['buy']/b['usd'],b['transactions'],t-b['start'],t-self.start,
           meta['price_log'],self.previous/self.high-1,len(self.closed),t-self.price_time]
        for n in (5,10):
            arr=self.closed[-n:]; f.append(len(arr)/n)
            f.extend(self.summary(arr) if len(arr)==n else [np.nan]*7)
        if len(self.closed)>=10:
            recent=self.summary(self.closed[-5:]); prior=self.summary(self.closed[-10:-5])
            f.extend([recent[0]-prior[0],np.log1p(recent[4])-np.log1p(prior[4]),
                      np.log1p(recent[5])-np.log1p(prior[5]),recent[6]-prior[6]])
        else:f.extend([np.nan]*4)
        assert len(f)==len(NAMES) and not np.isinf(f).any()
        return np.array(f,dtype=np.float32),meta

    @staticmethod
    def summary(arr):
        duration=arr[-1]['end']-arr[0]['start'];usd=sum(b['usd'] for b in arr)
        return [math.log(arr[-1]['close']/arr[0]['open']),float(np.std([b['return'] for b in arr])),
                arr[-1]['close']/max(b['high'] for b in arr)-1,duration,
                usd/duration if duration>0 else np.nan,
                sum(b['transactions'] for b in arr)/duration if duration>0 else np.nan,
                sum(b['buy'] for b in arr)/usd]
