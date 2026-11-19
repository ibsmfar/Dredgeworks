"""Read-only ten-minute health snapshot for the Alpha experiment."""
import json,os,shutil,subprocess,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'
def main():
 record={'time':time.time(),'local_free_gib':shutil.disk_usage(ROOT).free/1024**3,'archive_mounted':Path('/Volumes/Seagate Backup Plus Drive/ML').is_dir()}
 if record['archive_mounted']:record['archive_free_gib']=shutil.disk_usage('/Volumes/Seagate Backup Plus Drive/ML').free/1024**3
 for n in ('supervisor','data_status','fit_status','report_status'):
  p=OUT/(n+'.json')
  if p.exists():record[n]=json.loads(p.read_text());record[n]['status_age_seconds']=time.time()-p.stat().st_mtime
 c=OUT/'cohort.json'
 if c.exists():record['coins']={s:sum(map(len,ds.values())) for s,ds in json.loads(c.read_text()).items()}
 for name in ('supervisor','data_status'):
  if name in record:
   pid=record[name].get('pid')
   if pid:record[name]['process']=subprocess.run(['ps','-p',str(pid),'-o','pid,etime,%cpu,rss,command'],capture_output=True,text=True).stdout.strip()
 record['vm_stat']=subprocess.run(['vm_stat'],capture_output=True,text=True).stdout
 (OUT/'health').mkdir(exist_ok=True);(OUT/'health'/f'{int(time.time())}.json').write_text(json.dumps(record,indent=2)+'\n');print(json.dumps({k:v for k,v in record.items() if k!='vm_stat'},indent=2))
if __name__=='__main__':main()
