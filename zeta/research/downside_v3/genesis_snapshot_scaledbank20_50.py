"""Historical-snapshot comparison with a fixed USD1000 physical SOL-side entry floor."""
import copy,fcntl,inspect,os,shutil,sys,time,traceback
from pathlib import Path
import numpy as np
from . import genesis_top2 as t
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pool import Pool,buy,sell,fee
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha

OUT=ROOT/'zeta/generated/genesis_snapshot_sizes20_50_scaledbank_20261010_v1'
BASE=t.OUT
Z3=ROOT/'zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1/top_0.005'

class HistoricalQuotePool:
    """Store actual modeled lot quantities; each order quotes historical reserves.

    Size-specific constant-product impact and fees apply within each quote.
    Our fills do not alter subsequent historical snapshots or other orders.
    This deliberately excludes cumulative own impact and market response.
    """
    def __init__(self,historical):self.historical=historical;self.lots={}
    def update(self,historical):self.historical=historical
    def state(self):return self.historical
    def buy(self,lot,budget):
        if lot in self.lots:raise ValueError('Duplicate inventory')
        tokens,spent,deposit=buy(self.state(),budget)
        self.lots[lot]=tokens
        return tokens,spent,deposit
    def sell(self,lot):
        proceeds,debit=sell(self.state(),self.lots[lot])
        if proceeds<0:raise ValueError('Negative net proceeds after integer fees')
        del self.lots[lot]
        return proceeds,debit

def next_retry(times,relative_at,delay,end):
    j=int(np.searchsorted(times,relative_at,side='right'))
    return float(times[j]+delay) if j<len(times) and times[j]+delay<end else None

def meaningful_checks():
    p=Pool(10**12,100*10**9,0,20,5,5,0);q=HistoricalQuotePool(p)
    a=q.buy(1,10**9);b=q.buy(2,10**9)
    assert a==b and q.state()==p and len(q.lots)==2
    proceeds,_=q.sell(1);assert 0<proceeds<a[1] and 1 not in q.lots and 2 in q.lots
    invalid=Pool(0,0,0,20,5,5,0);q.update(invalid)
    try:q.sell(2)
    except ValueError:pass
    else:raise AssertionError('Invalid historical state accepted')
    assert 2 in q.lots
    q.update(p);q.sell(2);assert not q.lots
    assert next_retry(np.array([1.,1.,3.]),1.1,.9,10)==3.9
    assert next_retry(np.array([1.,3.]),3.1,.9,10) is None
    assert next_retry(np.array([1.,3.]),1.1,.9,3.5) is None
    assert buy(p,5*10**9)[0]<5*buy(p,10**9)[0]

def pulse(stage,**kw):
    d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw);write(OUT/'status.json',d);print(d,flush=True)

def kernel(folder,ticket,bank):
    source=inspect.getsource(g.replay.simulate)
    replacements={
        'CashBook(round(100*1e9/firstfx),100000000)':f'CashBook(round({bank}*1e9/firstfx),{bank*1000000})',
        'budget=round(1e9/fx)':f'budget=round({ticket}*1e9/fx)',
        'book.reserve(lot_id,budget,1000000,FEE,FEE,setup)':f'book.reserve(lot_id,budget,{ticket*1000000},FEE,FEE,setup)',
        "except ValueError:\n                counts['unresolved_exit']+=1\n                records.append(dict(a,status='unresolved_exit_inventory_retained'));continue":
        """except ValueError as error:
                counts['exit_quote_unavailable']+=1
                a.setdefault('exit_quote_errors',[]).append(dict(at=t,error=str(error)))
                retry=next_retry(z['times'],t-rows[ci]['start'],DELAY_SELL,rows[ci]['end']-rows[ci]['start'])
                if retry is not None:
                    counts['exit_quote_retries_scheduled']+=1
                    a.setdefault('first_exit_at',a['exit_at'])
                    a['exit_at']=rows[ci]['start']+retry
                    push(a['exit_at'],1,ci,lot_id)
                else:
                    counts['unresolved_exit']+=1
                    records.append(dict(a,status='unresolved_exit_inventory_retained'))
                continue"""}
    replacements.update({
        "shared=state(ci,t,z['signal_state'][j]);budget=": "shared=state(ci,t,z['signal_state'][j])\n                if shared.state().quote*fx/1e9<1000:\n                    counts['skipped_low_liquidity_signal']+=1;continue\n                budget=",
        "shared=state(ci,t);tokens,spent,_=buy(shared.state(),a['budget'])": "shared=state(ci,t)\n                if shared.state().quote*a['fx']/1e9<1000:\n                    book.cancel(lot_id);setup_pending.discard(ci)\n                    counts['skipped_low_liquidity_arrival']+=1\n                    records.append(dict(a,status='cancelled_low_liquidity_no_submission'))\n                    continue\n                tokens,spent,_=buy(shared.state(),a['budget'])"})
    for old,new in replacements.items():
        if source.count(old)!=1:raise ValueError('Kernel compatibility mismatch: '+old)
        source=source.replace(old,new)
    p=folder/'snapshot_kernel.py';p.write_text(source)
    ns=dict(g.replay.__dict__);ns.update(OUT=folder,SharedPool=HistoricalQuotePool,next_retry=next_retry)
    exec(compile(source,str(p),'exec'),ns)
    return ns['simulate'],replacements,sha(p)

def reconcile(folder,rows,results,ticket,bank):
    books={};tapes={}
    for key,r in results.items():
        records=read(folder/'replay'/f'{key}_trades.json');closed=[x for x in records if x['status']=='closed'];unresolved=[x for x in records if x['status']=='unresolved_exit_inventory_retained'];failed=[x for x in records if x['status']=='failed_slippage']
        credit=0.;fees={};contributions={}
        for x in records:
            assert x['budget']==round(ticket*1e9/x['fx'])
            contributions[x['coin']]=contributions.get(x['coin'],0)+x.get('net_usd',0)
            if x['status'] not in ('closed','unresolved_exit_inventory_retained'):continue
            ci=x['coin']
            if ci not in tapes:
                with np.load(g.local(g.TAPES/'tapes'/f"{rows[ci]['mint']}.npz")) as z:tapes[ci]={k:z[k] for k in ('times','valid','pools')}
            z=tapes[ci]
            def at(ts):
                j=int(np.searchsorted(z['times'],ts-rows[ci]['start'],side='right')-1)
                assert j>=0 and z['valid'][j]
                return Pool(*map(int,z['pools'][j]))
            p=at(x['entry_at']);tokens,spent,_=buy(p,x['budget']);assert (tokens,spent)==(x['tokens'],x['spent'])
            net=x['budget']*10000//(10000+sum(p.rates));net-=max(0,net+sum(fee(net,b) for b in p.rates)-x['budget'])
            anchors=[(p,net)]
            if x['status']=='closed':
                p=at(x['exit_at']);proceeds,_=sell(p,tokens);assert proceeds==x['proceeds']
                assert x['net_lamports']==proceeds-spent-20000
                anchors.append((p,p.reserve*tokens//(p.base+tokens)))
            for p,anchor in anchors:
                for name,b in zip(('lp','protocol','creator','cashback'),p.rates):fees[name]=fees.get(name,0)+fee(anchor,b)
                if x['status']=='closed':credit+=fee(anchor,p.cashback)*x['fx']/1e9
        net=sum(x.get('net_lamports',0) for x in records);usd=sum(x.get('net_usd',0) for x in records)
        deposit=sum(x['actual_setup'] for x in closed+unresolved)
        assert net==round(r['realized_net_sol']*1e9) and abs(usd-r['realized_net_usd_entry_fx'])<1e-8
        assert round(r['ending_cash_sol']*1e9)+deposit+sum(x['spent']+10000 for x in unresolved)-round(r['initial_sol']*1e9)==net
        assert deposit==round(r['deposits_sol']*1e9)
        assert (2*len(closed)+len(failed)+len(unresolved))*10000==round(r['network_fees_sol']*1e9)
        assert len(closed)==r['counts'].get('closed',0) and len(unresolved)==r['unresolved_positions']
        assert abs(r['initial_sol']*r['initial_fx']-bank)<1e-6
        with np.load(folder/'replay'/f'{key}_timeline.npz') as z:tl=z['timeline']
        if len(tl):
            assert tl[:,1].min()>=0 and tl[:,2].max()<=bank+1e-8
            assert int(tl[-1,1])==round(r['ending_cash_sol']*1e9)
            dd=np.maximum.accumulate(np.r_[round(r['initial_sol']*1e9),tl[:,5]])[1:]-tl[:,5]
            assert int(dd.max())==round(r['max_cost_book_drawdown_sol']*1e9)
        cost=sum((x['spent']+10000)*x['fx']/1e9 for x in unresolved)
        books[key]=dict(cash_pnl_usd=usd,bankroll_return=usd/bank,closed_cashback_accrual_usd=credit,
            unresolved_cost_and_buy_fee_usd=cost,pnl_after_unresolved_full_writeoff_usd=usd-cost,
            closed_coins=len({x['coin'] for x in closed}),fee_components_lamports=fees,
            cash_pnl_without_best_five_recorded_coin_contributions=usd-sum(sorted(contributions.values(),reverse=True)[:5]),
            historical_snapshot_fills_and_cash_fees_capacity_verified=True)
    write(folder/'VERIFICATION.json',dict(at=time.time(),coins=1000,books=books,
        interpretation='Independent historical-snapshot quotes with order-size impact; no cumulative own pool impact, no market response. Retry only after later observed state plus pinned sell delay; unavailable quotes model no submitted transaction. Accounting validation is not live validation.',
        results_sha256=sha(folder/'replay/results.json')))
    return books

def main():
    OUT.mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        write(OUT/'process.json',dict(pid=os.getpid(),argv=sys.argv,at=time.time()))
        try:
            meaningful_checks();write(OUT/'CHECKS.json',dict(snapshot_no_persistent_mutation=True,inventory_retained_after_failed_quote=True,recovery_and_retry_boundary_verified=True,size_impact_and_roundtrip_fees_verified=True))
            if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local free space below10GiB')
            reference=read(BASE/'RUN_PROTOCOL.json');z3=read(Z3/'RUN_PROTOCOL.json');rows=read(BASE/'cohort.json')
            for v in ('equal_coin','unnormalized'):reference['models'][v]=z3['models'][v]
            reference['models']={v:reference['models'][v] for v in ('equal_coin','unnormalized')}
            for m in reference['models'].values():
                if sha(g.local(m['model']))!=m['sha256'] or sha(g.local(m['predictions']))!=m['prediction_sha256']:raise ValueError('Frozen model/prediction changed')
            write(OUT/'PROTOCOL.json',dict(code_sha256=sha(__file__),parent_protocols_sha256=[sha(BASE/'RUN_PROTOCOL.json'),sha(Z3/'RUN_PROTOCOL.json')],
                comparisons=[dict(ticket_usd=n,bankroll_usd=n*100,cap_usd=n*100,max_pending_and_open_positions=100) for n in [20,30,40,50]],
                liquidity_filter=dict(minimum_physical_quote_usd=1000,checks=['signal','buy_arrival'],virtual_quote_excluded=True,cancel_without_submission_fee=True),models=reference['models'],coins=1000,local_only=True,external_access=False,retraining=False,live_policy_changed=False,
                assumptions='Each fill quotes saved historical reserves; constant-product size impact and fees included per fill. Cumulative own impact and historical market response excluded. No extrapolated liquidity.',
                exit_recovery='When historical quote unavailable, retry after next observed historical state plus existing sell-delay proxy until end of tape. No network fee charged for an unavailable quote without modeled submission.'))
            original=g.OUT;g.OUT=OUT
            try:g.validate(rows)
            finally:g.OUT=original
            summary={}
            for ticket,bank in [(20,2000),(30,3000),(40,4000),(50,5000)]:
                folder=OUT/f'ticket{ticket}_bank{bank}';folder.mkdir(exist_ok=True);write(folder/'cohort.json',rows)
                if not (folder/'tapes').exists():(folder/'tapes').symlink_to(g.local(g.TAPES/'tapes'),target_is_directory=True)
                fn,changes,h=kernel(folder,ticket,bank);g.replay.simulate=fn
                # Later kernel compilation must read the original function, not the replacement.
                run=copy.deepcopy(reference);run.update(ticket_usd=ticket,initial_cash_usd=bank,acquisition_cap_usd=bank,
                    minimum_physical_quote_usd=1000,liquidity_check_times=['signal','buy_arrival'],pool_method='independent historical-snapshot quotes',kernel_replacements=changes,kernel_sha256=h,runner_sha256=sha(__file__),cutoff_source='Frozen previous thresholds: original development top2%; Zeta3 development top0.5%.')
                write(folder/'RUN_PROTOCOL.json',run);t.OUT=folder
                pulse('replaying',ticket=ticket,bankroll=bank)
                t.run_books(rows,run,20);results=t.run_books(rows,run)
                for sub in ('smoke_20','replay'):
                    reports=read(folder/sub/'results.json')
                    for key,r in reports.items():
                        r.update(ticket_usd=ticket,initial_cash_usd=bank,acquisition_cap_usd=bank,pool_method=run['pool_method'],cutoff_source=run['cutoff_source'])
                        write(folder/sub/f'{key}.json',r)
                    write(folder/sub/'results.json',reports)
                results=read(folder/'replay/results.json');summary[folder.name]=reconcile(folder,rows,results,ticket,bank)
                write(folder/'COMPLETE.json',dict(coins=1000,books=4,verification_sha256=sha(folder/'VERIFICATION.json')))
                g.replay.simulate=ORIGINAL_SIMULATE
                write(OUT/'RESULTS.json',summary)
            write(OUT/'COMPLETE.json',dict(at=time.time(),coins=1000,books=16,protocol_sha256=sha(OUT/'PROTOCOL.json'),results_sha256=sha(OUT/'RESULTS.json')))
            pulse('complete',books=16,free_local_gib=shutil.disk_usage(ROOT).free/1024**3)
        except Exception as e:
            write(OUT/'ERROR.json',dict(at=time.time(),error=str(e),traceback=traceback.format_exc()));raise

ORIGINAL_SIMULATE=g.replay.simulate
if __name__=='__main__':main()
