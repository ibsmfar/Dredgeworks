"""Async runtime. Feed consumption does not await quote/submission workers.

No archival writer. Own-order journaling is synchronous and durable before sends.
Paper mode uses observed marks and is explicitly not an execution estimate.
"""
import asyncio,time,json,math
from collections import defaultdict
from .engine import OPEN,JournalFailure
from .market import Market,PROGRAM,MIGRATION
from .transport import stream
from .broker import actual_fill

class Runtime:
    def __init__(self,engine,model,broker,session,key,paper=True):
        self.engine,self.model,self.broker,self.session,self.key,self.paper=engine,model,broker,session,key,paper
        self.market=Market();self.fx=None;self.fx_at=0;self.tasks={};self.mint_locks=defaultdict(asyncio.Lock)
        self.running=True;self.sequence=0;self.worker_limit=asyncio.Semaphore(2)
    def launch(self,id,side):
        if id in self.tasks:return
        p=self.engine.state['positions'][id]
        if side=='sell' and time.time()<p.get('next_exit_attempt',0):return
        if side=='sell':p['next_exit_attempt']=time.time()+2
        task=asyncio.create_task(self.trade(id,side));self.tasks[id]=task
        def done(t):
            self.tasks.pop(id,None)
            if t.cancelled():return
            if t.exception() is not None:
                self.engine.entries_enabled=False
                self.engine.alert('worker_failure_'+type(t.exception()).__name__)
        task.add_done_callback(done)
    async def trade(self,id,side):
        p=self.engine.state['positions'][id]
        # Same-wallet token-account mutations for a mint are serialized.
        async with self.mint_locks[p['mint']],self.worker_limit:
            if self.paper:
                mark=self.market.marks.get(p['mint'])
                if not mark:
                    if side=='buy':self.engine.cancel_unsent(id)
                    return
                if side=='buy' and time.time()-p['signal_received_at']>self.engine.settings.max_signal_age_seconds:
                    self.engine.cancel_unsent(id);return
                self.sequence+=1;sig='paper-'+str(time.time_ns())+'-'+str(self.sequence)
                self.engine.prepared(id,side,sig,'',0,{'paper_mark':mark[0]})
                self.engine.submitted(sig)
                tokens=max(1,int(p['cost_lamports']/mark[0])) if side=='buy' else p['tokens']
                quote=p['cost_lamports'] if side=='buy' else int(tokens*mark[0])
                self.engine.fill(sig,tokens,quote,0,0,time.time(),self.fx,{'paper':True,'mark_age_seconds':time.time()-mark[1]})
                return
            if side=='sell' and not self.engine.reserve_exit_fee(id):return
            try:
                built=await self.broker.build(p,side)
            except Exception:
                if side=='buy':self.engine.cancel_unsent(id)
                else:self.engine.alert('exit_build_failed')
                return
            if side=='buy' and time.time()-p['signal_received_at']>self.engine.settings.max_signal_age_seconds:
                self.engine.cancel_unsent(id);return
            self.engine.prepared(id,side,built['signature'],built['wire'],built['last_valid_height'],built['quote'])
            try:
                returned=await self.broker.submit(built['wire'])
                if returned!=built['signature']:raise ValueError('Signature mismatch')
                self.engine.submitted(returned)
            except Exception:self.engine.unknown(built['signature'])
            # Do not free this mint for another send while the outcome is uncertain.
            while self.running and not self.engine.state['attempts'][built['signature']]['resolved']:
                await self.reconcile_one(built['signature']);await asyncio.sleep(.25)
    async def reconcile_one(self,sig):
        a=self.engine.state['attempts'][sig]
        if a['resolved']:return
        kind,tx=await self.broker.resolve(a)
        if kind=='unknown':return
        if kind=='expired':self.engine.failed(sig,proven=True);return
        p=self.engine.state['positions'][a['position']]
        f=actual_fill(tx,self.engine.state['wallet'],p['mint'],a['side'])
        if f['failed']:self.engine.failed(sig,fee=f['fee'],proven=True);return
        observed=time.time();quote=a['quote'];actual=f['tokens'] if a['side']=='buy' else f['quote_lamports']
        m={'quote_to_fill_slippage_bps':10000*(1-actual/quote['expected_output']),
           'submitted_to_observed_seconds':observed-a['submitted_at'] if a['submitted_at'] else None,
           'fill_observed_at':observed,'chain_block_time':f['at'],
           'signal_to_fill_price_change_bps':10000*((f['quote_lamports']/f['tokens'])/p['signal_price']-1) if a['side']=='buy' else None}
        # Observe landing time locally; chain blockTime is only whole-second precision.
        landed=float(f['at']) if f['at'] is not None else observed
        self.engine.fill(sig,f['tokens'],f['quote_lamports'],f['fee'],f['setup'],landed,self.fx,m)
    async def recover(self):
        if self.paper:
            for p in self.engine.state['positions'].values():
                if p['state']=='BUY_RESERVED':self.engine.cancel_unsent(p['id'])
            return
        for p in self.engine.state['positions'].values():
            if p['state']=='BUY_RESERVED':self.engine.cancel_unsent(p['id'])
        for sig,a in list(self.engine.state['attempts'].items()):
            if not a['resolved']:await self.reconcile_one(sig)
        if any(not a['resolved'] for a in self.engine.state['attempts'].values()):
            raise RuntimeError('Pending transaction still unknown; recovery must continue before entries')
        # Verify token holdings cover recorded lots; reject unexplained balances.
        actual={}
        for program in ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'):
            result=await self.broker.rpc.call('getTokenAccountsByOwner',[self.engine.state['wallet'],{'programId':program},{'encoding':'jsonParsed','commitment':'confirmed'}])
            for v in result['value']:
                info=v['account']['data']['parsed']['info'];actual[info['mint']]=actual.get(info['mint'],0)+int(info['tokenAmount']['amount'])
        expected={}
        for p in self.engine.state['positions'].values():
            if p['state'] in OPEN:expected[p['mint']]=expected.get(p['mint'],0)+p['tokens']
        if {k:v for k,v in actual.items() if v}!={k:v for k,v in expected.items() if v}:raise RuntimeError('Wallet inventory differs from ledger; reconcile before entries')
        balance=(await self.broker.rpc.call('getBalance',[self.engine.state['wallet'],{'commitment':'confirmed'}]))['value']
        floor=self.engine.state['protected_lamports']+self.engine.state['cash']+self.engine.state['fees_available']+self.engine.state['fees_reserved']
        if balance<floor:raise RuntimeError('Wallet SOL below accounted funds; reconcile before entries')
    async def price_loop(self):
        while self.running:
            try:self.fx=await self.broker.fx();self.fx_at=time.time()
            except Exception:self.engine.alert('fx_unavailable')
            await asyncio.sleep(15)
    async def timer_loop(self):
        while self.running:
            now=time.time();marks={mint:p for mint,(p,at) in self.market.marks.items() if now-at<2}
            for id in self.engine.exits(now,marks):self.launch(id,'sell')
            await asyncio.sleep(.05)
    async def feed_loop(self):
        while self.running:
            try:
                async for event in stream(self.session,self.key,[PROGRAM,MIGRATION]):
                    now=time.time()
                    if self.fx is None or now-self.fx_at>30:continue
                    # Helius transaction notifications carry transaction+meta within transaction.
                    tx=event['transaction'];slot=event['slot']
                    signals=self.market.consume(tx,slot,self.fx,now)
                    for signal in signals:
                        feature_at=time.time();p=self.model.predict(signal['row']);predicted_at=time.time()
                        if p<self.model.cutoff:continue
                        id=self.engine.reserve_buy(signal['signal'],signal['mint'],self.fx,signal['price'],now)
                        if id:
                            self.engine.state['positions'][id]['probability']=p
                            self.engine._save('prediction',{'position':id,'probability':p,'received_at':now,
                                'feature_at':feature_at,'predicted_at':predicted_at})
                            self.launch(id,'buy')
            except JournalFailure:raise
            except Exception as e:
                self.market.disconnected();self.engine.alert('feed_gap_'+type(e).__name__)
                await asyncio.sleep(1)
    async def run(self):
        self.fx=await self.broker.fx();self.fx_at=time.time()
        await self.recover();self.engine.entries_enabled=True
        await asyncio.gather(self.price_loop(),self.timer_loop(),self.feed_loop())
