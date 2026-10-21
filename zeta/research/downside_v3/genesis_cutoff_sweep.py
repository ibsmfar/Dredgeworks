"""User-authorized exploratory Zeta3 cutoff sweep; no model or live policy changes."""
import copy, fcntl, math, os, shutil, sys, time, traceback
from pathlib import Path
from collections import Counter
from . import genesis_top2 as t
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pipeline import ROOT, read, write, sha
import numpy as np

OUT=ROOT/'zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1'
REFERENCE=t.OUT
FRACTIONS=[.05,.01,.005,.001]

def pulse(stage, **kw):
    d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw)
    write(OUT/'status.json',d); print(d,flush=True)

def audit_book(folder,key,r):
    rs=read(folder/'replay'/f'{key}_trades.json')
    closed=[x for x in rs if x['status']=='closed']
    unresolved=[x for x in rs if x['status']=='unresolved_exit_inventory_retained']
    for x in closed:
        assert x['net_lamports']==x['proceeds']-x['spent']-2*g.replay.FEE
    assert len(closed)==r['counts'].get('closed',0)
    assert len(unresolved)==r['unresolved_positions']
    assert sum(x.get('net_lamports',0) for x in rs)==round(r['realized_net_sol']*1e9)
    cost=sum((x['spent']+g.replay.FEE)*x['fx']/1e9 for x in unresolved)
    with np.load(folder/'replay'/f'{key}_timeline.npz') as z:tl=z['timeline']
    if len(tl):
        assert np.min(tl[:,1])>=0
        assert np.max(tl[:,2])<=100+1e-8
    contribution=Counter()
    for x in rs:contribution[x['coin']]+=x.get('net_usd',0)
    best=sorted(contribution.values(),reverse=True)
    return dict(unresolved_cost_and_buy_fee_usd=cost,
        cash_pnl_after_full_unresolved_writeoff_usd=r['realized_net_usd_entry_fx']-cost,
        cash_pnl_without_best_five_coin_contributions_usd=r['realized_net_usd_entry_fx']-sum(best[:5]),
        closed_coins=len({x['coin'] for x in closed}),
        worst_closed_return=min((x['return_value'] for x in closed),default=None),
        records_cash_and_capacity_verified=True)

def main():
    OUT.mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        write(OUT/'process.json',dict(pid=os.getpid(),argv=sys.argv,at=time.time()))
        try:
            if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local free space below10GiB')
            reference=read(REFERENCE/'RUN_PROTOCOL.json');rows=read(REFERENCE/'cohort.json')
            policies=[];devhash={}
            for v in ('equal_coin','unnormalized'):
                m=reference['models'][v]
                if sha(g.local(m['model']))!=m['sha256'] or sha(g.local(m['predictions']))!=m['prediction_sha256']:
                    raise ValueError('Frozen model/prediction digest changed')
                path=g.local(t.SCREEN/f'{v}_development_predictions.npz');devhash[v]=sha(path)
                with np.load(path) as z:p=z['p']
                if not np.isfinite(p).all():raise ValueError('Nonfinite development scores')
                for f in FRACTIONS:
                    n=math.ceil(len(p)*f);cut=float(np.partition(p,len(p)-n)[len(p)-n])
                    policies.append(dict(model=v,top_fraction=f,cutoff=cut,development_rows=len(p),development_admitted=int((p>=cut).sum())))
            spec=dict(at=None,scope_coins=1000,models=['equal_coin','unnormalized'],fractions=FRACTIONS,
                policies=policies,development_prediction_sha256=devhash,reference_protocol_sha256=sha(REFERENCE/'RUN_PROTOCOL.json'),
                local_only=True,external_access=False,retraining=False,live_policy_changed=False,
                interpretation='Exploratory exposed Genesis sweep, not fresh validation or deployment selection.',
                code_sha256=sha(__file__),replay_wrapper_sha256=sha(t.__file__))
            if (OUT/'PROTOCOL.json').exists() and read(OUT/'PROTOCOL.json')!=spec:raise ValueError('Sweep protocol changed')
            write(OUT/'PROTOCOL.json',spec)
            old=g.OUT;g.OUT=OUT
            try:g.validate(rows)
            finally:g.OUT=old
            summary=[]
            for fraction in FRACTIONS:
                folder=OUT/f'top_{fraction:g}';folder.mkdir(exist_ok=True)
                run=copy.deepcopy(reference);run['models']={v:run['models'][v] for v in ('equal_coin','unnormalized')}
                for v,m in run['models'].items():m['cutoff']=next(x['cutoff'] for x in policies if x['model']==v and x['top_fraction']==fraction)
                run.update(cutoff_source=f'Fixed Aug23 development top {fraction*100:g}% thresholds; exploratory exposed Genesis evaluation.',sweep_protocol_sha256=sha(OUT/'PROTOCOL.json'))
                write(folder/'RUN_PROTOCOL.json',run);write(folder/'cohort.json',rows)
                link=folder/'tapes'
                if not link.exists():link.symlink_to(g.local(g.TAPES/'tapes'),target_is_directory=True)
                t.OUT=folder
                pulse('replaying',development_top_fraction=fraction)
                t.run_books(rows,run,20)
                results=t.run_books(rows,run)
                cashback=t.reconcile(rows,results)
                for key,r in results.items():
                    audit=audit_book(folder,key,r)
                    summary.append(dict(top_fraction=fraction,book=key,cutoff=r['cutoff'],cash_pnl_usd=r['realized_net_usd_entry_fx'],
                        win_rate=r['win_rate'],average_winner=r['average_winner'],average_loser=r['average_loser'],
                        counts=r['counts'],unresolved_positions=r['unresolved_positions'],
                        cashback_accrued_usd=cashback[key]['closed_cashback_accrual_usd_entry_fx'],**audit))
                write(folder/'COMPLETE.json',dict(coins=1000,books=4,verification_sha256=sha(folder/'VERIFICATION.json')))
                write(OUT/'RESULTS.json',summary)
                pulse('policy_complete',development_top_fraction=fraction,books_completed=len(summary))
            write(OUT/'COMPLETE.json',dict(at=time.time(),coins=1000,books=16,protocol_sha256=sha(OUT/'PROTOCOL.json'),results_sha256=sha(OUT/'RESULTS.json')))
            pulse('complete',books=16,local_free_gib=shutil.disk_usage(ROOT).free/1024**3)
        except Exception as e:
            write(OUT/'ERROR.json',dict(at=time.time(),error=str(e),traceback=traceback.format_exc()));raise

if __name__=='__main__':main()
