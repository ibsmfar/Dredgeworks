"""Read-only process/resource evidence for the Zeta heartbeat."""
import subprocess,time,json,shutil
from .scale import OUT,ROOT,read,write

def command(args):
 try:return subprocess.run(args,capture_output=True,text=True,timeout=10).stdout.strip()
 except Exception as e:return str(e)
def main():
 now=time.time();paths=['status.json','run.log','supervisor.json','runtime_checkpoint.json','REPORT_COMPLETE.json']
 evidence=dict(at=now,processes='\n'.join(v for v in command(['ps','-axo','pid,ppid,etime,%cpu,rss,command']).splitlines() if 'alpha.zeta.scale' in v),
 local_free_bytes=shutil.disk_usage(ROOT).free,archive_free_bytes=shutil.disk_usage('/Volumes/Seagate Backup Plus Drive').free,
 mounts='\n'.join(v for v in command(['mount']).splitlines() if 'Seagate' in v),memory=command(['vm_stat']),swap=command(['sysctl','vm.swapusage']),
 files={v:dict(mtime=(OUT/v).stat().st_mtime,bytes=(OUT/v).stat().st_size) for v in paths if (OUT/v).exists()},status=read(OUT/'status.json') if (OUT/'status.json').exists() else None,
 cached_coins=len(list((OUT/'coins').glob('*.json'))),fit_counts=[p.parent.name for p in (OUT/'fits').glob('*/COMPLETE.json')])
 write(OUT/'health'/f'{int(now)}.json',evidence);print(json.dumps(evidence,indent=2))
if __name__=='__main__':main()
