"""Authorized local Genesis diagnostic: repeated entries versus one pending/open lot per coin.

Historical reserve observations replace the baseline. Own fills mutate the shared
pool only until the next observation: a documented snapshot-epoch approximation,
not a reconstruction of unobserved historical order flow. No original artifacts
or frozen models are changed.
"""
import os, sys, json, time, hashlib, heapq, fcntl, traceback, shutil, collections
from pathlib import Path
from dataclasses import replace
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from zeta.research.execution_aware_v2.pool import Pool, buy, sell
from zeta.research.execution_aware_v2.cash import CashBook
from zeta.research.execution_aware_v2.protocol import buy_can_fill

ROOT=Path('/Users/ibrahim/anon_code/kill_trenches')
OUT=ROOT/'zeta/generated/genesis_overlap_policy_20261012_v1'
PARENT=ROOT/'zeta/generated/genesis_snapshot_ticket10_bank1000_20261010_v1/ticket10_bank1000'
SOURCE=ROOT/'zeta/generated/zeta_unseen_20261004_v1/coins'
TAPES=ROOT/'zeta/generated/genesis_zeta_2_barrier_20261007_v1/tapes'
BUY_DELAY=.8641496000036729
SELL_DELAY=.9009818556034459
FEE=10000
TICKET=10
BANK=1000

def guard(event,args):
    if event=='open' and isinstance(args[0],(str,bytes,os.PathLike)) and os.fsdecode(args[0]).startswith('/Volumes/'):
        raise RuntimeError('All external drive access prohibited')
sys.addaudithook(guard)

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read(p):return json.loads(Path(p).read_text())
def write(p,x):
    p=Path(p);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(x,indent=2,allow_nan=False));tmp.replace(p)
def pulse(stage,**kw):
    x=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw);write(OUT/'status.json',x);print(json.dumps(x),flush=True)

class EpochPool:
    """No resets between own fills sharing an observed state; no permanent deltas."""
    def __init__(self):self.index=None;self.pool=None
    def at(self,index,historical):
        if self.index!=index:self.index=index;self.pool=historical
        return self.pool
    def buy(self,budget):
        tokens,spent,deposit=buy(self.pool,budget)
        self.pool=replace(self.pool,base=self.pool.base-tokens,quote=self.pool.quote+deposit)
        assert self.pool.valid()
        return tokens,spent,deposit
    def sell(self,tokens):
        proceeds,debit=sell(self.pool,tokens)
        self.pool=replace(self.pool,base=self.pool.base+tokens,quote=self.pool.quote-debit)
        assert self.pool.valid()
        return proceeds,debit

def checks():
    p=Pool(10**15,100*10**9,0,20,5,5,0);q=EpochPool();q.at(1,p)
    x=q.buy(10**9);y=q.buy(10**9)
    assert y[0]<x[0] and q.at(1,p)!=p
    q.at(2,p);assert q.pool==p
    a=q.sell(10**12);b=q.sell(10**12);assert b[0]<a[0]
    book=CashBook(10**9,10000000)
    assert book.reserve(1,10**8,1000000,FEE,FEE,0)=='admitted'
    assert book.lots[1].state=='pending';book.cancel(1);assert not book.lots
    return dict(shared_buy_price_impact=True,shared_sell_price_impact=True,new_observation_epoch_reset=True,pending_reservation_and_cancel=True)

def simulate(rows,tapes,signals,policy,setup):
    first=min(r['start'] for r in rows);end=max(r['end'] for r in rows)
    firstfx=tapes[min(range(len(rows)),key=lambda i:rows[i]['start'])]['fx']
    book=CashBook(round(BANK*1e9/firstfx),BANK*1000000)
    events=[];seq=0
    def push(t,k,ci,data):
        nonlocal seq
        seq+=1;heapq.heappush(events,(float(t),k,rows[ci]['mint'],seq,ci,data))
    for ci,j in signals:push(rows[ci]['start']+tapes[ci]['signal_age'][j],2,ci,int(j))
    pools={};active=collections.defaultdict(set);attempts={};created=set();setup_pending=set()
    counts=collections.Counter();records=[];fills=[];timeline=[];peak_coin=0;peak_positions=0
    # Incremental last-trade-price marks; every held coin price update is an event.
    quantities=collections.defaultdict(int);epochs=collections.Counter();marks={};badmarks=set();marktotal=0.
    def mark(ci,t,schedule):
        nonlocal marktotal
        if ci in marks:marktotal-=marks.pop(ci)
        badmarks.discard(ci)
        if quantities[ci]==0:return
        z=tapes[ci];ts=z['mark_times'];j=int(np.searchsorted(ts,t-rows[ci]['start'],side='right')-1)
        if j<0 or not np.isfinite(z['mark_prices'][j]) or z['mark_prices'][j]<=0:badmarks.add(ci)
        else:
            v=quantities[ci]*float(z['mark_prices'][j]);marks[ci]=v;marktotal+=v
        if schedule and j+1<len(ts):push(rows[ci]['start']+ts[j+1],-1,ci,epochs[ci])
    def historical(ci,t,origin=None):
        z=tapes[ci];j=int(origin) if origin is not None else int(np.searchsorted(z['times'],t-rows[ci]['start'],side='right')-1)
        if j<0 or not z['valid'][j]:raise ValueError('Unknown historical state')
        return j,Pool(*map(int,z['pools'][j]))
    def execution(ci,t):
        j,p=historical(ci,t);q=pools.setdefault(ci,EpochPool());q.at(j,p);return j,q
    def cancel(lot,ci):book.cancel(lot);active[ci].remove(lot);setup_pending.discard(ci)
    def point(t):
        assert book.reconcile() and book.cash>=0 and book.available>=0
        assert book.committed_capacity<=BANK*1000000
        assert sum(map(len,active.values()))==len(book.lots)
        if policy=='one_open':assert all(len(x)<=1 for x in active.values())
        equity=np.nan if badmarks else book.cash+marktotal
        timeline.append((t,book.cash,book.available,book.realized,book.deposits,equity,len(book.lots)))
    point(first)
    handled=0
    while events:
        t,kind,mint,serial,ci,data=heapq.heappop(events);handled+=1;z=tapes[ci]
        if kind==-1:
            if quantities[ci] and data==epochs[ci]:mark(ci,t,True);point(t)
            continue
        if kind==2:
            counts['signals']+=1
            if policy=='one_open' and active[ci]:counts['skipped_coin_already_pending_or_open']+=1;continue
            if t+BUY_DELAY+300+SELL_DELAY>=rows[ci]['end']:counts['incomplete_horizon']+=1;continue
            fx=z['fx'];budget=round(TICKET*1e9/fx)
            try:
                _,p=historical(ci,t,z['signal_state'][data])
                if p.quote*fx/1e9<1000:counts['skipped_low_liquidity_signal']+=1;continue
                quoted,_,_=buy(p,budget)
            except ValueError:counts['unknown_or_nonfillable_decision']+=1;continue
            deposit=setup if ci not in created and ci not in setup_pending else 0
            admission=book.reserve(serial,budget,TICKET*1000000,FEE,FEE,deposit)
            if admission!='admitted':counts['skipped_'+admission]+=1;continue
            if deposit:setup_pending.add(ci)
            a=dict(lot=serial,coin=ci,mint=mint,signal_at=t,entry_at=t+BUY_DELAY,fx=fx,budget=budget,quoted=quoted,setup=deposit)
            attempts[serial]=a;active[ci].add(serial);counts['admitted']+=1;push(t+BUY_DELAY,0,ci,serial)
            peak_coin=max(peak_coin,len(active[ci]));peak_positions=max(peak_positions,len(book.lots))
        elif kind==0:
            lot=data;a=attempts[lot]
            try:
                j,q=execution(ci,t);p=q.pool
                if p.quote*a['fx']/1e9<1000:
                    cancel(lot,ci);counts['cancelled_low_liquidity_arrival']+=1;records.append(dict(a,status='cancelled_low_liquidity_no_submission'));point(t);continue
                tokens,spent,_=buy(p,a['budget'])
            except ValueError as e:
                cancel(lot,ci);counts['unknown_entry_no_submission']+=1;records.append(dict(a,status='unknown_entry_no_submission',error=str(e)));point(t);continue
            if not buy_can_fill(tokens,a['quoted']):
                book.resolve_buy(lot,filled=False);active[ci].remove(lot);setup_pending.discard(ci);counts['failed_buy']+=1
                records.append(dict(a,status='failed_slippage',net_lamports=-FEE,net_usd=-FEE*a['fx']/1e9));point(t);continue
            actual_setup=a['setup'] if ci not in created else 0
            if ci not in created and a['setup']==0 and setup:
                cancel(lot,ci);counts['account_setup_unfunded']+=1;records.append(dict(a,status='cancelled_setup_unfunded_no_submission'));point(t);continue
            pre=q.pool;tok,paid,delta=q.buy(a['budget']);assert (tok,paid)==(tokens,spent)
            fills.append(dict(at=t,coin=ci,lot=lot,kind='buy',state_index=j,before=list(pre.__dict__.values()),after=list(q.pool.__dict__.values()),budget=a['budget'],tokens=tok,spent=paid,quote_change=delta))
            book.resolve_buy(lot,filled=True,spent=spent,setup_paid=actual_setup);created.add(ci);setup_pending.discard(ci);counts['filled_buys']+=1
            a.update(tokens=tokens,spent=spent,actual_setup=actual_setup)
            new=quantities[ci]==0
            if new:epochs[ci]+=1
            quantities[ci]+=tokens;mark(ci,t,new)
            anchor=spent/tokens;mt=z['market_times'];lo=int(np.searchsorted(mt,t-rows[ci]['start'],side='right'));hi=int(np.searchsorted(mt,t-rows[ci]['start']+300,side='right'))
            returns=z['prices'][lo:hi]/anchor-1;hits=np.flatnonzero((returns>=.2)|(returns<=-.1))
            if len(hits):
                h=lo+int(hits[0]);trigger=rows[ci]['start']+mt[h];reason='upper' if z['prices'][h]/anchor-1>=.2 else 'lower';a['trigger_return']=float(z['prices'][h]/anchor-1)
            else:trigger=t+300;reason='timeout'
            a.update(trigger_at=float(trigger),reason=reason,exit_at=float(trigger+SELL_DELAY));push(trigger+SELL_DELAY,1,ci,lot)
        else:
            lot=data;a=attempts[lot]
            try:j,q=execution(ci,t);pre=q.pool;proceeds,debit=q.sell(a['tokens'])
            except ValueError as e:
                counts['exit_quote_unavailable']+=1;a.setdefault('exit_errors',[]).append(dict(at=t,error=str(e)))
                ix=int(np.searchsorted(z['times'],t-rows[ci]['start'],side='right'))
                if ix<len(z['times']) and rows[ci]['start']+z['times'][ix]+SELL_DELAY<rows[ci]['end']:
                    a['exit_at']=float(rows[ci]['start']+z['times'][ix]+SELL_DELAY);push(a['exit_at'],1,ci,lot);counts['retry_scheduled']+=1
                else:records.append(dict(a,status='unresolved_exit_inventory_retained'));counts['unresolved_exit']+=1
                point(t);continue
            fills.append(dict(at=t,coin=ci,lot=lot,kind='sell',state_index=j,before=list(pre.__dict__.values()),after=list(q.pool.__dict__.values()),tokens=a['tokens'],proceeds=proceeds,quote_change=-debit))
            book.resolve_sell(lot,filled=True,proceeds=proceeds,fee=FEE);active[ci].remove(lot);quantities[ci]-=a['tokens'];assert quantities[ci]>=0
            if not quantities[ci]:epochs[ci]+=1
            mark(ci,t,False);counts['closed']+=1;net=proceeds-a['spent']-2*FEE
            records.append(dict(a,status='closed',proceeds=proceeds,net_lamports=net,net_usd=net*a['fx']/1e9,return_value=net/a['spent'],hold_seconds=t-a['entry_at']))
        point(t)
    point(end)
    # Independent arithmetic and same-state execution checks for every fill.
    previous={}
    for f in fills:
        p=Pool(*f['before']);post=Pool(*f['after']);ident=(f['coin'],f['state_index'])
        if ident in previous:assert previous[ident]==p
        else:assert p==Pool(*map(int,tapes[f['coin']]['pools'][f['state_index']]))
        if f['kind']=='buy':
            tok,paid,dep=buy(p,f['budget']);assert (tok,paid,dep)==(f['tokens'],f['spent'],f['quote_change']);assert post==replace(p,base=p.base-tok,quote=p.quote+dep)
        else:
            net,debit=sell(p,f['tokens']);assert net==f['proceeds'] and -debit==f['quote_change'];assert post==replace(p,base=p.base+f['tokens'],quote=p.quote-debit)
        previous[ident]=post
    cs=[r for r in records if r['status']=='closed'];failed=[r for r in records if r['status']=='failed_slippage'];unresolved=[r for r in records if r['status']=='unresolved_exit_inventory_retained']
    assert sum(r['net_lamports'] for r in cs+failed)==book.realized
    assert (len(cs)*2+len(failed)+len(unresolved))*FEE==book.fees
    assert sum(r['actual_setup'] for r in cs+unresolved)==book.deposits
    ar=np.array(timeline);valid=np.isfinite(ar[:,5]);equity=ar[valid,5]*firstfx/1e9;high=np.maximum.accumulate(equity);dd=high-equity
    rr=np.array([r['return_value'] for r in cs]);bycoin=collections.defaultdict(float)
    for r in records:bycoin[r['coin']]+=r.get('net_usd',0)
    result=dict(policy=policy,counts=dict(counts),ticket_usd=TICKET,initial_cash_usd=BANK,initial_sol=book.initial/1e9,initial_fx=firstfx,ending_cash_sol=book.cash/1e9,deposits_sol=book.deposits/1e9,realized_net_sol=book.realized/1e9,realized_net_usd_entry_fx=sum(r.get('net_usd',0) for r in records),network_fees_sol=book.fees/1e9,closed_trades=len(cs),closed_coins=len({r['coin'] for r in cs}),win_rate=float((rr>0).mean()) if len(rr) else None,mean_return=float(rr.mean()) if len(rr) else None,average_winner=float(rr[rr>0].mean()) if (rr>0).any() else None,average_loser=float(rr[rr<0].mean()) if (rr<0).any() else None,worst_coin_net_usd=min(bycoin.values()) if bycoin else 0,unresolved_positions=len(unresolved),unresolved_cost_usd=sum((r['spent']+FEE)*r['fx']/1e9 for r in unresolved),max_pending_open_per_coin=peak_coin,max_pending_open_total=peak_positions,minimum_mtm_aum_usd=float(equity.min()),maximum_mtm_drawdown_pct=float(np.max(dd/high)*100),maximum_mtm_drawdown_usd=float(dd.max()),unknown_mtm_points=int((~valid).sum()),cash_and_capacity_verified=True,shared_epoch_fills_verified=True,setup_lamports=setup)
    return result,records,fills,ar

def main():
    OUT.mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        write(OUT/'process.json',dict(pid=os.getpid(),argv=sys.argv,started=time.time()))
        try:
            if shutil.disk_usage(ROOT).free<10*2**30:raise RuntimeError('Local free space below10GiB')
            write(OUT/'CHECKS.json',checks());spec=read(PARENT/'RUN_PROTOCOL.json');rows=read(PARENT/'cohort.json');assert len(rows)==1000
            models={m:spec['models'][m] for m in ['equal_coin','unnormalized']}
            for x in models.values():assert sha(x['model'])==x['sha256'] and sha(x['predictions'])==x['prediction_sha256']
            protocol=dict(name='Repeated versus one pending/open position per coin',source_sha256=sha(__file__),parent_protocol_sha256=sha(PARENT/'RUN_PROTOCOL.json'),models=models,coins=1000,ticket_usd=10,initial_cash_usd=1000,acquisition_cap_usd=1000,policies=['repeated','one_open'],account_scenarios={'existing':0,'ATA':2039280},buy_delay=BUY_DELAY,sell_delay=SELL_DELAY,submission_lamports=FEE,liquidity_floor_physical_quote_usd=1000,buy_slippage_bps=100,upper=.2,lower=-.1,timeout_seconds=300,execution='Sequential own buys/sells share mutable reserves within the same recorded state index. At the next historical observation, reset to that snapshot. No permanent hypothetical overlay, no invented historical flows.',valuation='cash + summed held raw tokens times last recorded trade price; ATA deposits excluded and separately reported',coin_lock='One-open includes pending buys and open inventory; release on cancellation/failure/completed sell; no cooldown, re-entry allowed after flat',exposure='Repeatedly exposed Genesis. Descriptive policy diagnostic, not fresh selection/confirmation',local_only=True,external_drive_access=False,retraining=False,live_policy_changed=False)
            if (OUT/'PROTOCOL.json').exists():assert read(OUT/'PROTOCOL.json')==protocol,'Protocol mismatch; preserve evidence'
            else:write(OUT/'PROTOCOL.json',protocol)
            tapes=[];active_sizes=[];inputs={}
            for ci,r in enumerate(rows):
                p=TAPES/(r['mint']+'.npz');meta=read(p.with_suffix('.json'));assert sha(p)==meta['sha256'];inputs[str(p)]=meta['sha256']
                with np.load(p) as z:d={k:z[k] for k in z.files}
                d['times']=d['times'].astype(float);d['market_times']=d['times'][d['market']];keep=np.r_[np.where(d['market_times'][:-1]!=d['market_times'][1:])[0],len(d['market_times'])-1];d['mark_times']=d['market_times'][keep];d['mark_prices']=d['prices'][keep];d['fx']=meta['fx'];tapes.append(d)
                cp=SOURCE/(r['mint']+'.npz');assert sha(cp)==r['sha256'];inputs[str(cp)]=r['sha256']
                with np.load(cp) as z:active=np.flatnonzero(z['k']==0);active_sizes.append((len(z['k']),active))
                assert len(active)==len(d['signal_age'])
                if ci%200==0:pulse('verifying_local_inputs',coins=ci,total=1000)
            write(OUT/'INPUTS_VERIFIED.json',dict(coins=1000,inputs=inputs,models=models))
            summary={}
            for model,x in models.items():
                with np.load(x['predictions']) as z:scores=z['p']
                offset=0;signals=[]
                for ci,(n,active) in enumerate(active_sizes):
                    p=scores[offset:offset+n][active];offset+=n;signals.extend((ci,int(j)) for j in np.flatnonzero(p>=x['cutoff']))
                assert offset==len(scores)
                for scenario,setup in [('existing',0),('ATA',2039280)]:
                    for policy in ['repeated','one_open']:
                        name=f'{model}_{scenario}_{policy}';folder=OUT/name;folder.mkdir(exist_ok=True)
                        if (folder/'COMPLETE.json').exists():
                            done=read(folder/'COMPLETE.json');assert done['protocol_sha256']==sha(OUT/'PROTOCOL.json') and done['results_sha256']==sha(folder/'RESULTS.json');summary[name]=read(folder/'RESULTS.json');continue
                        pulse('replaying',book=name,signals=len(signals),completed_books=len(summary),total_books=8)
                        result,records,fills,timeline=simulate(rows,tapes,signals,policy,setup)
                        result.update(model=model,cutoff=x['cutoff'],scope_coins=1000);write(folder/'RESULTS.json',result);write(folder/'TRADES.json',records);write(folder/'FILL_AUDIT.json',fills);np.savez_compressed(folder/'TIMELINE.npz',timeline=timeline)
                        write(folder/'COMPLETE.json',dict(protocol_sha256=sha(OUT/'PROTOCOL.json'),results_sha256=sha(folder/'RESULTS.json'),trades_sha256=sha(folder/'TRADES.json'),fill_audit_sha256=sha(folder/'FILL_AUDIT.json'),timeline_sha256=sha(folder/'TIMELINE.npz')));summary[name]=result;write(OUT/'RESULTS.json',summary)
            charts(summary)
            write(OUT/'COMPLETE.json',dict(at=time.time(),books=8,scope_coins=1000,protocol_sha256=sha(OUT/'PROTOCOL.json'),results_sha256=sha(OUT/'RESULTS.json'),not_live_profitability=True));pulse('complete',books=8,free_local_gib=shutil.disk_usage(ROOT).free/2**30)
        except Exception as e:
            write(OUT/'ERROR.json',dict(at=time.time(),error=str(e),traceback=traceback.format_exc()));raise

def charts(summary):
    import base64
    plt.rcParams.update({'text.parse_math':False,'axes.spines.top':False,'axes.spines.right':False,'axes.facecolor':'#faf7fc'})
    fig,axes=plt.subplots(2,2,figsize=(14,9))
    for i,model in enumerate(['equal_coin','unnormalized']):
        for j,sc in enumerate(['existing','ATA']):
            ax=axes[i,j]
            for policy,color in [('repeated','#df4996'),('one_open','#7541bd')]:
                name=f'{model}_{sc}_{policy}';b=summary[name]
                with np.load(OUT/name/'TIMELINE.npz') as z:a=z['timeline']
                ax.plot((a[:,0]-a[0,0])/3600,a[:,5]*b['initial_fx']/1e9,color=color,lw=1,label=f"{policy}: net ${b['realized_net_usd_entry_fx']:+.2f}")
            ax.axhline(1000,color='black',lw=.7,ls='--');ax.set(title=f'{model} / {sc}',xlabel='Hours since first cohort graduation',ylabel='Mark-to-market AUM USD',ylim=(0,None));ax.legend(fontsize=8)
    fig.suptitle('Same execution kernel: repeated entries vs one pending/open lot per coin',fontsize=15);fig.tight_layout(rect=[0,.03,1,.94]);fig.text(.01,.005,'$10 tickets / $1000 bankroll; recorded-state sequential fills; frozen thresholds; Genesis diagnostic, not fresh/live validation.',fontsize=9);fig.savefig(OUT/'policy_comparison.png',dpi=165);plt.close(fig)
    h=['<!doctype html><html><head><meta charset="utf-8"><title>Zeta overlapping-entry policy comparison</title><style>body{font:16px/1.5 system-ui;color:#302344;background:#faf7fc;max-width:1250px;margin:30px auto;padding:20px}img{width:100%}table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:9px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style></head><body><h1>Repeated entries versus one pending/open position per coin</h1><p>$10 tickets, $1,000 cash/acquisition cap, all1,000 Genesis coins, frozen Zeta3 models/cutoffs, same fees/latency/liquidity floor. One-open includes pending buys and permits re-entry after exit. No new tuning.</p><p>Own fills share reserves sequentially within each observed state; the next historical snapshot resets the pool. This avoids independent simultaneous fills and the old permanently accumulated overlay, but is still an approximation without cumulative counterfactual impact or other traders’ response. Previously exposed Genesis is not fresh confirmation. ATA deposits are locked without modeled refunds; AUM follows cash+tokens×last trade price.</p><img src="data:image/png;base64,'+base64.b64encode((OUT/'policy_comparison.png').read_bytes()).decode()+'"><table><tr><th>Book</th><th>Net PnL USD</th><th>Closed</th><th>Coins</th><th>Win %</th><th>Minimum AUM</th><th>Drawdown %</th><th>Worst coin USD</th><th>Peak lots/coin</th><th>Unknown/unresolved</th></tr>']
    for name,b in summary.items():h.append(f"<tr><td>{name}</td><td>{b['realized_net_usd_entry_fx']:+.2f}</td><td>{b['closed_trades']}</td><td>{b['closed_coins']}</td><td>{100*b['win_rate']:.1f}</td><td>{b['minimum_mtm_aum_usd']:.2f}</td><td>{b['maximum_mtm_drawdown_pct']:.1f}</td><td>{b['worst_coin_net_usd']:.2f}</td><td>{b['max_pending_open_per_coin']}</td><td>{b['unknown_mtm_points']}/{b['unresolved_positions']}</td></tr>")
    h.append('</table><p>Model/prediction/cache hashes, immutable protocol, full trades, pre/post reserve arithmetic audit and MTM timelines are saved beside this report. PnL uses historical entry-day FX; curves use fixed initial FX. This comparison also changes the common execution kernel from earlier replays, so old headline results are not the current-policy control.</p></body></html>');(OUT/'Comparison.html').write_text('\n'.join(h))

if __name__=='__main__':main()
