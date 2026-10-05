"""Read-only 350-development-coin audit; resumable isolated derived labels."""
import fcntl,hashlib,json,os,time
from pathlib import Path
import numpy as np
from .labels import first_touch

ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'
OUT=ROOT/'alpha/generated/barrier_lightgbm_20261002_v1'

def write(path,value):
    tmp=path.with_suffix('.json.tmp');tmp.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n');tmp.replace(path)

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def run():
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'coins').mkdir(exist_ok=True)
    with (OUT/'audit.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        source=json.loads((SOURCE/'cohort.json').read_text())['train'];days=sorted(source)
        cohort=[source[day][i] for i in range(100) for day in days][:350]
        frozen=dict(source_cohort_sha256=sha(SOURCE/'cohort.json'),coins=cohort,upper=.20,lower=.05,horizon_seconds=300,coverage='Origins strictly before history end minus 600 seconds; retained scored-origin tape only')
        if (OUT/'audit_cohort.json').exists():
            assert json.loads((OUT/'audit_cohort.json').read_text())==frozen
        else:write(OUT/'audit_cohort.json',frozen)
        records=[]
        for ordinal,r in enumerate(cohort):
            assert sha(r['path'])==r['sha256'],'Source cache changed'
            record_path=OUT/'coins'/(r['mint']+'.json')
            if record_path.exists():records.append(json.loads(record_path.read_text()));continue
            write(OUT/'audit_status.json',dict(status='running',pid=os.getpid(),completed=len(records),total=350,mint=r['mint'],updated=time.time()))
            with np.load(r['path']) as z:
                age=z['age'];kind=z['k'];endpoint=z['y'];x=z['x']
                barrier,touch=first_touch(age,x[:,7],r['end']-r['start'])
                use=barrier!=-100;stats={}
                for k,name in [(0,'active'),(1,'quiet')]:
                    m=use&(kind==k);count=int(m.sum())
                    if not count:continue
                    cm=np.zeros((5,3),np.int64);np.add.at(cm,(endpoint[m],barrier[m]+1),1)
                    hit=m&(touch>=0);delta=age[touch[hit]]-age[hit]
                    stats[name]=dict(rows=count,endpoint_by_barrier_counts=cm.tolist(),endpoint_by_barrier_share=(cm/count).tolist(),upside_first=int((barrier[m]==1).sum()),upside_first_endpoint_not_large=int(((barrier==1)&(endpoint!=4)&m).sum()),endpoint_large_not_upside_first=int(((endpoint==4)&(barrier!=1)&m).sum()),downside_first=int((barrier[m]==-1).sum()),expiration=int((barrier[m]==0).sum()),raw_time_to_touch_seconds_quantiles=np.quantile(delta,[0,.25,.5,.75,1]).tolist() if len(delta) else None)
                # Derived copies are isolated; original cache files are never written.
                derived=OUT/'coins'/(r['mint']+'.npz')
                np.savez_compressed(derived,x=x[use,:25],age=age[use],k=kind[use],endpoint=endpoint[use],barrier=barrier[use],touch_delay=np.where(touch[use]>=0,age[np.maximum(touch[use],0)]-age[use],-1))
                rec=dict(mint=r['mint'],day=r['day'],source_sha256=r['sha256'],derived_sha256=sha(derived),source_rows=len(age),excluded_coverage_rows=int((~use).sum()),metrics=stats)
                write(record_path,rec);records.append(rec)
            if len(records)%25==0:print(f'Audited {len(records)}/350 coins',flush=True)
        totals={}
        for name in ['active','quiet']:
            items=[r['metrics'][name] for r in records if name in r['metrics']]
            counts=sum((np.array(s['endpoint_by_barrier_counts']) for s in items),np.zeros((5,3),int))
            mass=np.mean([s['endpoint_by_barrier_share'] for s in items],axis=0)
            totals[name]=dict(coins=len(items),rows=int(counts.sum()),endpoint_by_barrier_counts=counts.tolist(),endpoint_by_barrier_equal_coin=mass.tolist(),barrier_share_equal_coin=mass.sum(0).tolist(),upside_first_endpoint_not_large_equal_coin=float(mass[:4,2].sum()),endpoint_large_not_upside_first_equal_coin=float(mass[4,:2].sum()))
        write(OUT/'audit_summary.json',dict(updated=time.time(),coins=len(records),source_split='training_only',upper=.20,lower=.05,horizon_seconds=300,barrier_column_order=['downside_first','expiration','upside_first'],endpoint_row_order=['crash','loss','flat','moderate_gain','large_gain'],metrics=totals,records=records,limitations=['Coverage-safe retained prefix; final ten minutes excluded','Float32 relative execution-price marks; raw boundary verification pending','No executable PnL or causal explanation established','Reserved labels and prior artifacts untouched']))
        write(OUT/'audit_status.json',dict(status='complete',pid=os.getpid(),completed=len(records),total=350,updated=time.time()))
        print('Audit complete; isolated labels and summary saved',flush=True)

if __name__=='__main__':run()
