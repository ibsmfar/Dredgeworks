"""Reconstruct recorded failures without retrying trades or changing any replay."""
import time
from collections import Counter
from dataclasses import replace,asdict
import numpy as np
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pool import Pool,SharedPool,buy,sell
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha

OUT=ROOT/'zeta/generated/genesis_unresolved_audit_20261010_v1'

def quote_error(p,tokens):
    try:
        proceeds,debit=sell(p,tokens)
        return dict(fillable=True,proceeds_lamports=proceeds,debit_lamports=debit)
    except ValueError as e:return dict(fillable=False,error=str(e))

def audit(folder,key):
    rows=read(folder/'cohort.json');report=read(folder/'replay'/f'{key}.json');rs=read(folder/'replay'/f'{key}_trades.json')
    tapes={};shared={};failures=[];events=[];errors=Counter();rawfillable=0;laterfillable=0
    for r in rs:
        if r['status'] in ('closed','unresolved_exit_inventory_retained'):
            events.extend([(r['entry_at'],0,rows[r['coin']]['mint'],r['lot'],r),(r['exit_at'],1,rows[r['coin']]['mint'],r['lot'],r)])
    for at,kind,_,lot,r in sorted(events,key=lambda x:x[:4]):
        ci=r['coin'];row=rows[ci]
        if ci not in tapes:
            p=g.local(g.TAPES/'tapes'/f"{row['mint']}.npz");m=read(p.with_suffix('.json'))
            if sha(p)!=m['sha256']:raise ValueError('Tape digest mismatch')
            with np.load(p) as z:tapes[ci]={k:z[k] for k in ('times','valid','pools')}
        z=tapes[ci];j=int(np.searchsorted(z['times'],at-row['start'],side='right')-1)
        h=Pool(*map(int,z['pools'][j])) if j>=0 and z['valid'][j] else None
        if h is not None:
            if ci not in shared:shared[ci]=SharedPool(h)
            else:shared[ci].update(h)
        if kind==0:
            assert h is not None
            tokens,spent,_=shared[ci].buy(lot,r['budget'])
            assert tokens==r['tokens'] and spent==r['spent']
            continue
        s=shared[ci]
        adjusted=replace(h,base=h.base+s.base_delta,quote=h.quote+s.quote_delta) if h else None
        try:
            if h is None:raise ValueError('Unknown historical state')
            proceeds,_=s.sell(lot)
        except ValueError as e:
            if r['status']!='unresolved_exit_inventory_retained':raise
            error=str(e);errors[error]+=1
            raw=quote_error(h,r['tokens']) if h else dict(fillable=False,error='Unknown historical state')
            rawfillable+=raw['fillable']
            _,_,deposit=buy(Pool(*map(int,z['pools'][int(np.searchsorted(z['times'],r['entry_at']-row['start'],side='right')-1)])),r['budget']) if False else (None,None,None)
            # Frozen-delta future compatibility is diagnostic only: no actual retry or liquidation.
            future=None
            for q in range(j+1,len(z['times'])):
                if not z['valid'][q]:continue
                hp=Pool(*map(int,z['pools'][q]));ap=replace(hp,base=hp.base+s.base_delta,quote=hp.quote+s.quote_delta)
                check=quote_error(ap,r['tokens'])
                if check['fillable']:
                    future=dict(seconds_after_failed_attempt=float(z['times'][q]+row['start']-at),**check);break
            laterfillable+=future is not None
            failures.append(dict(mint=row['mint'],lot=lot,ticket_usd=r['budget']*r['fx']/1e9,
                reason=r['reason'],at=at,error=error,historical=asdict(h) if h else None,
                own_base_delta=s.base_delta,own_quote_delta=s.quote_delta,adjusted=asdict(adjusted) if adjusted else None,
                tokens=r['tokens'],historical_pool_without_own_overlay=raw,
                later_compatible_state_with_frozen_deltas=future))
        else:
            assert r['status']=='closed' and proceeds==r['proceeds']
    assert len(failures)==report['unresolved_positions']
    return dict(unresolved=len(failures),distinct_coins=len({f['mint'] for f in failures}),errors=dict(errors),
        historical_no_overlay_fillable=rawfillable,later_frozen_overlay_compatible=laterfillable,
        negative_adjusted_base=sum(f['adjusted'] is not None and f['adjusted']['base']<=0 for f in failures),
        negative_adjusted_quote=sum(f['adjusted'] is not None and f['adjusted']['quote']<0 for f in failures),
        failures=failures,records_sha256=sha(folder/'replay'/f'{key}_trades.json'))

def main():
    OUT.mkdir(exist_ok=True);books={}
    groups={'size1':ROOT/'zeta/generated/genesis_top2_20261010_v1',
        'size5_bank100':ROOT/'zeta/generated/genesis_size5_20261010_v1',
        'size5_bank500':ROOT/'zeta/generated/genesis_size5_bank500_20261010_v1'}
    for group,folder in groups.items():
        for model in ('original','equal_coin','unnormalized'):
            selected=ROOT/'zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1/top_0.005' if group=='size1' and model!='original' else folder
            for scenario in ('existing_accounts','standard_ata'):
                key=model+'_'+scenario;name=group+'_'+key
                books[name]=audit(selected,key)
                print(name,{k:v for k,v in books[name].items() if k not in ('failures','records_sha256')},flush=True)
                write(OUT/'REPORT.json',dict(at=time.time(),books=books,
                    interpretation='Exact failure reproduction. Historical no-overlay quotes are diagnostic, not a consistent alternative replay. Later compatibility freezes own deltas, ignores subsequent own trades and assumes future data observation; no liquidation or retry invented.'))
    write(OUT/'COMPLETE.json',dict(at=time.time(),books=len(books),report_sha256=sha(OUT/'REPORT.json'),source_sha256=sha(__file__)))

if __name__=='__main__':main()
