"""Per-entry lifecycle with globally serialized reservations and idempotent fills.

Network workers return facts through these methods. A timeout in transport is
UNKNOWN, never FAILED. Unknown buys retain capital; unknown sells retain tokens.
"""
from dataclasses import asdict
import math,time,uuid
from .config import Settings

class JournalFailure(RuntimeError): pass

OPEN=('BUY_RESERVED','BUY_SUBMITTED','BUY_UNKNOWN','OPEN','EXIT_REQUIRED','SELL_RESERVED','SELL_SUBMITTED','SELL_UNKNOWN')

class Engine:
    def __init__(self,ledger,settings=None):
        self.ledger=ledger;self.settings=settings or Settings();self.state=ledger.load()
        self.entries_enabled=False # Reconcile chain state before enabling after restart.
    def initialize(self,balance_lamports,wallet_address,mode):
        if self.state:
            if self.state['wallet']!=wallet_address or self.state['mode']!=mode:raise ValueError('Ledger wallet/mode mismatch')
            return # NEVER reset budgets at restart or after a deposit.
        if not isinstance(balance_lamports,int) or balance_lamports<=0:raise ValueError('Invalid balance')
        budget=balance_lamports//2;trading=budget*2//3
        self.state={'wallet':wallet_address,'mode':mode,'initial_balance':balance_lamports,
          'protected_lamports':balance_lamports-budget,'trading_initial':trading,'cash':trading,
          'fee_initial':budget-trading,'fees_available':budget-trading,'fees_reserved':0,'fees_spent':0,
          'setup_locked':0,'positions':{},'seen_signals':{},'attempts':{},'skips':{},'alerts':[],
          'gross_pnl_lamports':0,'realized_net_pnl_usd':0.,'created':time.time()}
        self._save('initialized',{'budget_lamports':budget,'protected_lamports':balance_lamports-budget})
    def _save(self,kind,details):
        self.check()
        try:self.ledger.commit(self.state,kind,details)
        except Exception:
            self.entries_enabled=False
            raise JournalFailure('Durable order journal unavailable') from None
    def check(self):
        s=self.state
        for key in ('cash','fees_available','fees_reserved','fees_spent','setup_locked'):
            if s[key]<0:raise AssertionError('Negative '+key)
        live=[p for p in s['positions'].values() if p['state'] in OPEN]
        assert len(live)<=self.settings.max_positions
        assert sum(p['commit_usd'] for p in live)<=self.settings.cap_usd+1e-9
        assert s['fees_available']+s['fees_reserved']+s['fees_spent']+s['setup_locked']==s['fee_initial']
        assert s['cash']+sum(p['cost_lamports'] for p in live)==s['trading_initial']+s['gross_pnl_lamports']
    def skip(self,reason):
        s=self.state['skips'];s[reason]=s.get(reason,0)+1
        self._save('skipped',{'reason':reason});return None
    def reserve_buy(self,signal,mint,usd_per_sol,reference_price,received_at,now=None):
        now=time.time() if now is None else now;s=self.state
        if not self.entries_enabled:return self.skip('entries_disabled')
        if not all(math.isfinite(x) and x>0 for x in (usd_per_sol,reference_price)):return self.skip('invalid_price')
        if now-received_at<0 or now-received_at>self.settings.max_signal_age_seconds:return self.skip('stale_signal')
        if signal in s['seen_signals']:return self.skip('duplicate_signal')
        # Mark all considered signals, including capacity misses, to prevent delayed replay entries.
        s['seen_signals'][signal]=now
        live=[p for p in s['positions'].values() if p['state'] in OPEN]
        if any(p['state'] in ('EXIT_REQUIRED','SELL_RESERVED','SELL_SUBMITTED','SELL_UNKNOWN') for p in live):return self.skip('exit_priority')
        if len(live)>=10:return self.skip('capacity')
        amount=int(self.settings.position_usd/usd_per_sol*1e9)
        if amount<=0 or s['cash']<amount:return self.skip('cash')
        fee=self.settings.max_fee_lamports or 0;setup=self.settings.max_setup_lamports or 0
        # Reserve both entry and exit fee allowance before accepting an entry.
        if s['fees_available']<2*fee+setup:return self.skip('fee_budget')
        s['fees_available']-=2*fee+setup;s['fees_reserved']+=2*fee+setup;s['cash']-=amount
        id=uuid.uuid4().hex
        p={'id':id,'signal':signal,'mint':mint,'state':'BUY_RESERVED','cost_lamports':amount,
           'commit_usd':self.settings.position_usd,'tokens':0,'fee_reserve':2*fee+setup,
           'protected_lamports':s['protected_lamports'],'signal_price':reference_price,'signal_received_at':received_at,'signal_usd_per_sol':usd_per_sol,
           'entry_at':None,'entry_price':None,'entry_usd_per_sol':None,'exit_reason':None,'attempt':None}
        s['positions'][id]=p;self._save('buy_reserved',p);return id
    def reserve_exit_fee(self,id):
        p=self.state['positions'][id]
        required=(self.settings.max_fee_lamports or 0)+(self.settings.max_setup_lamports or 0)
        short=max(0,required-p['fee_reserve'])
        if short>self.state['fees_available']:
            self.entries_enabled=False;self.alert('fee_budget_insufficient_for_exit');return False
        if short:
            self.state['fees_available']-=short;self.state['fees_reserved']+=short;p['fee_reserve']+=short
            self._save('exit_fee_reserved',{'position':id,'lamports':short})
        return True
    def prepared(self,id,side,signature,raw_transaction,last_valid_height,quote):
        p=self.state['positions'][id]
        allowed=('BUY_RESERVED',) if side=='buy' else ('EXIT_REQUIRED',)
        if p['state'] not in allowed:raise ValueError('Invalid submission state')
        if signature in self.state['attempts']:raise ValueError('Duplicate attempt signature')
        a={'signature':signature,'position':id,'side':side,'wire':raw_transaction,'last_valid_height':last_valid_height,
           'quote':quote,'prepared_at':time.time(),'submitted_at':None,'resolved':False}
        self.state['attempts'][signature]=a;p['attempt']=signature;p['state']='BUY_SUBMITTED' if side=='buy' else 'SELL_SUBMITTED'
        self._save('prepared',{'position':id,'side':side,'signature':signature,'quote':quote})
    def submitted(self,signature):
        a=self.state['attempts'][signature];a['submitted_at']=time.time()
        self._save('submitted',{'signature':signature,'at':a['submitted_at']})
    def unknown(self,signature):
        a=self.state['attempts'][signature]
        if a['resolved']:return
        self.state['positions'][a['position']]['state']='BUY_UNKNOWN' if a['side']=='buy' else 'SELL_UNKNOWN'
        self._save('outcome_unknown',{'signature':signature})
    def _fees(self,p,fee,setup):
        if fee<0 or setup<0 or fee+setup>p['fee_reserve']:raise ValueError('Fee/setup exceeds reserved allowance; reconcile manually')
        self.state['fees_reserved']-=fee+setup;p['fee_reserve']-=fee+setup
        self.state['fees_spent']+=fee;self.state['setup_locked']+=setup
    def _release_fees(self,p):
        self.state['fees_available']+=p['fee_reserve'];self.state['fees_reserved']-=p['fee_reserve'];p['fee_reserve']=0
    def failed(self,signature,fee=0,proven=False):
        if not proven:raise ValueError('Uncertainty must not release reservations')
        a=self.state['attempts'][signature]
        if a['resolved']:return
        p=self.state['positions'][a['position']];self._fees(p,fee,0);a['resolved']=True;p['attempt']=None
        if a['side']=='buy':
            self.state['cash']+=p['cost_lamports'];p['state']='BUY_FAILED';self._release_fees(p)
        else:p['state']='EXIT_REQUIRED'
        self._save('failed',{'signature':signature,'fee_lamports':fee})
    def cancel_unsent(self,id):
        p=self.state['positions'][id]
        if p['state']!='BUY_RESERVED' or p['attempt']:raise ValueError('Cannot cancel a possibly submitted order')
        self.state['cash']+=p['cost_lamports'];p['state']='BUY_FAILED';self._release_fees(p)
        self._save('unsent_cancelled',{'position':id})
    def fill(self,signature,tokens,quote_lamports,fee,setup,at,usd_per_sol,measurements=None):
        a=self.state['attempts'][signature]
        if a['resolved']:return
        p=self.state['positions'][a['position']]
        if not isinstance(tokens,int) or tokens<=0 or quote_lamports<0 or not math.isfinite(usd_per_sol) or usd_per_sol<=0:
            raise ValueError('Invalid actual fill')
        if a['side']=='buy' and quote_lamports>p['cost_lamports']:raise ValueError('Buy exceeds reservation')
        if a['side']=='sell' and tokens!=p['tokens']:raise ValueError('Partial/unexpected sale requires reconciliation')
        self._fees(p,fee,setup)
        a['resolved']=True;a['landed_at']=at;p['attempt']=None
        if a['side']=='buy':
            self.state['cash']+=p['cost_lamports']-quote_lamports
            p.update(state='OPEN',tokens=tokens,cost_lamports=quote_lamports,entry_at=at,
                     entry_price=quote_lamports/tokens,entry_usd_per_sol=usd_per_sol)
        else:
            pnl=quote_lamports-p['cost_lamports'];self.state['cash']+=quote_lamports
            self.state['gross_pnl_lamports']+=pnl
            p.update(state='CLOSED',tokens=0,exit_at=at,exit_lamports=quote_lamports,gross_pnl_lamports=pnl)
            self._release_fees(p)
        self._save('fill',{'signature':signature,'position':p['id'],'side':a['side'],'tokens':tokens,
             'quote_lamports':quote_lamports,'fee_lamports':fee,'setup_lamports':setup,'usd_per_sol':usd_per_sol,
             'at':at,'measurements':measurements or {}})
        if self.state['cash']==0 and not any(x['state'] in OPEN for x in self.state['positions'].values()):
            self.alert('trading_bankroll_exhausted')
    def exits(self,now,marks):
        due=[]
        for p in self.state['positions'].values():
            if p['state']=='OPEN':
                reason=None
                if now-p['entry_at']>=self.settings.timeout_seconds:reason='timeout'
                elif p['mint'] in marks:
                    ret=marks[p['mint']]/p['entry_price']-1
                    if ret>=self.settings.take_profit:reason='take_profit'
                    elif ret<=self.settings.stop_loss:reason='stop_loss'
                if reason:
                    p['state']='EXIT_REQUIRED';p['exit_reason']=reason;p['exit_triggered_at']=now
                    self._save('exit_triggered',{'position':p['id'],'reason':reason,'at':now})
            if p['state']=='EXIT_REQUIRED':due.append(p['id'])
        return due
    def alert(self,reason):
        self.state['alerts'].append({'at':time.time(),'reason':reason});self._save('alert',{'reason':reason})
    def summary(self):
        s=self.state;live=[p for p in s['positions'].values() if p['state'] in OPEN]
        return {'mode':s['mode'],'cash_lamports':s['cash'],'protected_lamports':s['protected_lamports'],
                'committed_usd':sum(p['commit_usd'] for p in live),'positions':len(live),
                'closed':sum(p['state']=='CLOSED' for p in s['positions'].values()),
                'gross_pnl_lamports':s['gross_pnl_lamports'],'fees_spent_lamports':s['fees_spent'],
                'fee_budget_remaining_lamports':s['fees_available']+s['fees_reserved'],
                'setup_locked_lamports':s['setup_locked'],'skips':s['skips'],'alerts':s['alerts']}
