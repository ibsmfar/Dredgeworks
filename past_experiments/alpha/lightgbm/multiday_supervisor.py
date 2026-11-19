"""Single-owner resumable experiment supervisor."""
import fcntl,json,os,subprocess,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1';OUT.mkdir(parents=True,exist_ok=True)
def status(stage,**kw):
 p=OUT/'supervisor.json';t=p.with_suffix('.tmp');t.write_text(json.dumps(dict(stage=stage,pid=os.getpid(),updated=time.time(),**kw),indent=2));t.replace(p)
def main():
 lock=(OUT/'supervisor.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 for name,env,args in [('train_data','.venv-rl',['alpha.lightgbm.multiday_data','train']),('validation_data','.venv-rl',['alpha.lightgbm.multiday_data','validation']),('experiments','.venv-ml',['alpha.lightgbm.multiday_experiments','fit']),('test_data','.venv-rl',['alpha.lightgbm.multiday_data','test']),('report','.venv-ml',['alpha.lightgbm.multiday_experiments','report'])]:
  done=OUT/(name+'.done')
  if done.exists():continue
  status(name)
  log=(OUT/(name+'.log')).open('a',buffering=1)
  child=subprocess.Popen([str(ROOT/env/'bin/python'),'-u','-m',*args],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT);status(name,child_pid=child.pid)
  code=child.wait()
  if code:status('failed',failed_stage=name,exit_code=code);raise SystemExit(code)
  done.write_text(str(time.time()))
 status('complete')
if __name__=='__main__':main()
