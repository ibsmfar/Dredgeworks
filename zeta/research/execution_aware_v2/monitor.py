"""Read task state and save a timestamped progress snapshot; never launch jobs."""
from collections import Counter
from datetime import datetime,timezone
import os
import shutil
import subprocess
from .pipeline import OUT,ROOT,read,write


def main():
    now=datetime.now(timezone.utc);status=read(OUT/'status.json') if (OUT/'status.json').exists() else {}
    supervisor=read(OUT/'supervisor.json') if (OUT/'supervisor.json').exists() else {}
    processes=[]
    for pid in sorted(set(v['pid'] for v in (status,supervisor) if 'pid' in v)):
        result=subprocess.run(['ps','-p',str(pid),'-o','pid=,etime=,%cpu=,rss=,comm='],capture_output=True,text=True)
        processes.append(dict(pid=pid,present=result.returncode==0,details=result.stdout.strip()))
    audit=Counter();rows=0;counts=Counter();coins=0
    for path in (OUT/'coins').glob('*.json'):
        r=read(path);coins+=1;rows+=r['rows'];audit.update(r['audit'])
        for scenario,stats in r['counts'].items():
            for k,v in stats.items():counts[scenario+'_status_'+k]+=v
    value=dict(at=now.isoformat(),status=status,processes=processes,coins=coins,rows=rows,
               audit=dict(audit),label_status_counts=dict(counts),free_local_bytes=shutil.disk_usage(ROOT).free,
               archive_directory_present=os.path.isdir('/Volumes/Seagate Backup Plus Drive/ML/raw_day_shards'),
               models_trained=[v for v in (1,2) if (OUT/f'zeta_2_{v}/NET_TRAINED.json').exists()],
               barrier_diagnostics_trained=[v for v in (1,2) if (OUT/f'zeta_2_{v}/TRAINED.json').exists()],
               interpretation='Process presence is not progress; inspect stage timestamp and completed counts')
    target=OUT/'progress'/f"{now.strftime('%Y%m%dT%H%M%S%fZ')}.json";write(target,value)
    print(__import__('json').dumps(value,indent=2))


if __name__=='__main__':main()
