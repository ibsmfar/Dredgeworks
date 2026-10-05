"""Read-only local tuning health evidence."""
import subprocess,time,shutil,json
from .tune import OUT,read,write

def main():
 ps=subprocess.check_output(['ps','-axo','pid,ppid,%cpu,rss,etime,command'],text=True);lines=ps.splitlines();parents={line.split()[0] for line in lines if ' -m alpha.zeta.tune' in line and 'tune_health' not in line and '/bin/zsh' not in line}
 procs=[line for line in lines if len(line.split())>1 and (line.split()[0] in parents or line.split()[1] in parents)]
 state=dict(at=time.time(),processes=procs,local_free_bytes=shutil.disk_usage(OUT).free,swap=subprocess.check_output(['sysctl','vm.swapusage'],text=True),status=read(OUT/'status.json'),trials_completed=len(list((OUT/'trials').glob('trial*/COMPLETE.json'))),workers={str(p.parent.name):read(p) for p in (OUT/'trials').glob('*/status.json') if not (p.parent/'COMPLETE.json').exists()},log_mtime=(OUT/'run.log').stat().st_mtime)
 state['complexity_workers']={str(p.relative_to(OUT)):read(p) for p in (OUT/'complexity').glob('*/status*.json') if not (p.parent/f"fold{read(p)['fold']}.json").exists()}
 state['report_logs']={name:dict(mtime=(OUT/name).stat().st_mtime,tail=(OUT/name).read_text()[-1500:]) for name in ('report.log','complexity.log') if (OUT/name).exists()}
 write(OUT/'health'/f'{int(state["at"])}.json',state);print(json.dumps(state,indent=2))
if __name__=='__main__':main()
