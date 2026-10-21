"""Local-only USD5 ticket sensitivity; USD500 cash/cap, fixed existing cutoffs."""
import copy,fcntl,inspect,os,shutil,sys,time,traceback
from pathlib import Path
import numpy as np
from . import genesis_top2 as t
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha

OUT=ROOT/'zeta/generated/genesis_size5_bank500_20261010_v1'
BASE=t.OUT
Z3=ROOT/'zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1/top_0.005'

def pulse(stage,**kw):
    d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw)
    write(OUT/'status.json',d);print(d,flush=True)

def main():
    OUT.mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        write(OUT/'process.json',dict(at=time.time(),pid=os.getpid(),argv=sys.argv))
        try:
            if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local space below10GiB')
            spec=copy.deepcopy(read(BASE/'RUN_PROTOCOL.json'));z3=read(Z3/'RUN_PROTOCOL.json')
            for v in ('equal_coin','unnormalized'):spec['models'][v]=z3['models'][v]
            for m in spec['models'].values():
                if sha(g.local(m['model']))!=m['sha256'] or sha(g.local(m['predictions']))!=m['prediction_sha256']:raise ValueError('Model/prediction digest mismatch')
            source=inspect.getsource(g.replay.simulate)
            substitutions={'budget=round(1e9/fx)':'budget=round(5*1e9/fx)',
                           'book.reserve(lot_id,budget,1000000,FEE,FEE,setup)':'book.reserve(lot_id,budget,5000000,FEE,FEE,setup)',
                           'CashBook(round(100*1e9/firstfx),100000000)':'CashBook(round(500*1e9/firstfx),500000000)'}
            for old,new in substitutions.items():
                if source.count(old)!=1:raise ValueError('Ticket patch incompatible with preserved kernel')
                source=source.replace(old,new)
            patch=OUT/'simulate_size5.py'
            if patch.exists() and patch.read_text()!=source:raise ValueError('Patched kernel changed')
            patch.write_text(source)
            namespace=dict(g.replay.__dict__);namespace['OUT']=OUT
            exec(compile(source,str(patch),'exec'),namespace)
            spec.update(ticket_usd=5,initial_cash_usd=500,acquisition_cap_usd=500,cutoff_source='Unchanged previous thresholds: Zeta1 development top2%; both Zeta3 development top0.5%.',
                comparison='USD5 vs preserved USD1 books; USD500 starting cash and acquisition cap; preserves USD1/USD100 position count.',
                source_protocol_sha256=[sha(BASE/'RUN_PROTOCOL.json'),sha(Z3/'RUN_PROTOCOL.json')],
                ticket_patch=substitutions,patched_kernel_sha256=sha(patch),runner_sha256=sha(__file__))
            if (OUT/'RUN_PROTOCOL.json').exists() and read(OUT/'RUN_PROTOCOL.json')!=spec:raise ValueError('Protocol differs')
            write(OUT/'RUN_PROTOCOL.json',spec)
            rows=read(BASE/'cohort.json');write(OUT/'cohort.json',rows)
            link=OUT/'tapes'
            if not link.exists():link.symlink_to(g.local(g.TAPES/'tapes'),target_is_directory=True)
            old=g.OUT;g.OUT=OUT
            try:g.validate(rows)
            finally:g.OUT=old
            g.replay.simulate=namespace['simulate'];t.OUT=OUT
            # Helper labels are overwritten explicitly below; numerical thresholds remain pinned.
            t.run_books(rows,spec,20);results=t.run_books(rows,spec)
            for sub in ('smoke_20','replay'):
                reports=read(OUT/sub/'results.json')
                for key,r in reports.items():
                    r.update(ticket_usd=5,initial_cash_usd=500,acquisition_cap_usd=500,cutoff_source=spec['cutoff_source'])
                    write(OUT/sub/f'{key}.json',r)
                write(OUT/sub/'results.json',reports)
            results=read(OUT/'replay/results.json');t.reconcile(rows,results)
            audits={}
            for key,r in results.items():
                rs=read(OUT/'replay'/f'{key}_trades.json');cs=[x for x in rs if x['status']=='closed'];us=[x for x in rs if x['status']=='unresolved_exit_inventory_retained']
                for x in cs:assert x['net_lamports']==x['proceeds']-x['spent']-20000
                for x in rs:assert x['budget']==round(5*1e9/x['fx'])
                with np.load(OUT/'replay'/f'{key}_timeline.npz') as z:tl=z['timeline']
                if len(tl):assert tl[:,1].min()>=0 and tl[:,2].max()<=500+1e-8
                loss=sum((x['spent']+10000)*x['fx']/1e9 for x in us)
                audits[key]=dict(cash_pnl_usd=r['realized_net_usd_entry_fx'],unresolved_acquisition_and_buy_fee_usd=loss,
                    pnl_after_full_unresolved_writeoff_usd=r['realized_net_usd_entry_fx']-loss,
                    closed_coins=len({x['coin'] for x in cs}),all_ticket_sizes_and_cash_capacity_verified=True)
            write(OUT/'INDEPENDENT_AUDIT.json',audits)
            write(OUT/'COMPLETE.json',dict(at=time.time(),coins=1000,books=6,protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),verification_sha256=sha(OUT/'VERIFICATION.json'),audit_sha256=sha(OUT/'INDEPENDENT_AUDIT.json')))
            pulse('complete',coins=1000,books=6,free_local_gib=shutil.disk_usage(ROOT).free/1024**3)
        except Exception as e:
            write(OUT/'ERROR.json',dict(at=time.time(),error=str(e),traceback=traceback.format_exc()));raise

if __name__=='__main__':main()
