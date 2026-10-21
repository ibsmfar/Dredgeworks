"""Read-only task/process checks; writes local timestamped progress only."""
import datetime,json,subprocess,time,shutil
from pathlib import Path
from .run import ROOT,OUT,read,write

def main():
 d=dict(at=time.time(),task='Zeta 3.0',free_local_bytes=shutil.disk_usage(ROOT).free)
 for key in ('status','preparation_progress','process','fit_process','COMPLETE','ERROR'):
  p=OUT/(key+'.json')
  if p.exists():d[key]=read(p)
 processes=[]
 for key in ('process','fit_process'):
  if key not in d:continue
  pid=d[key]['pid'];r=subprocess.run(['ps','-p',str(pid),'-o','pid=,etime=,time=,command='],capture_output=True,text=True)
  line=r.stdout.strip();processes.append(dict(pid=pid,alive=bool(line),exact_task='zeta.research.downside_v3.run' in line,detail=line if 'zeta.research.downside_v3.run' in line else ''))
 d['process_checks']=processes;archive=Path('/Volumes/Seagate Backup Plus Drive/ML');d['drive_accessible']=archive.is_dir()
 mounts=subprocess.run(['mount'],capture_output=True,text=True).stdout.splitlines();matching=[x for x in mounts if ' on /Volumes/Seagate Backup Plus Drive ' in x];d['drive_read_only']=bool(matching) and all('read-only' in x for x in matching)
 d['severity_coins']=len(list((OUT/'severity').glob('*.json')))
 stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ');write(OUT/'progress'/f'{stamp}.json',d);print(json.dumps(d,indent=2))
if __name__=='__main__':main()
