"""Independent per-coin aggregation of saved fresh predictions."""
import json,hashlib,time,collections,shutil,subprocess
from pathlib import Path
import numpy as np
P=Path('alpha/generated/zeta_unseen_20261004_v1')
def read(f):return json.loads(f.read_text())
def digest(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def metrics(cm):
 tn,fp,fn,tp=cm;return np.array([tp/(tp+fp),tp/(tp+fn),2*tp/(2*tp+fp+fn)])
def main():
 rows=read(P/'cohort.json')['evaluation'];protocol=read(P/'protocol.json');r=read(P/'results.json');assert len(rows)==len({x['mint'] for x in rows})==1000;assert set(collections.Counter(x['day'] for x in rows).values())=={250}
 old=read(Path('alpha/generated/zeta_scale_20261003_v1/cohort.json'));assert not {x['mint'] for x in rows}&{x['mint'] for v in old.values() for x in v};mats={};audit={}
 for name,m in protocol['models'].items():
  assert digest(Path(m['path']))==m['sha256'];pred=np.load(P/(name+'_predictions.npz'))['p'];offset=0;cms=[];losses=[]
  for row in rows:
   path=P/'coins'/(row['mint']+'.npz');assert digest(path)==row['sha256']
   with np.load(path) as z:
    q=pred[offset:offset+len(z['k'])];offset+=len(z['k']);a=z['k']==0;y=z['barrier'][a];q=q[a];assert len(y)>0;call=q>=m['cutoff'];cm=np.bincount(2*y+call,minlength=4)/len(y);cms.append(cm);q=np.clip(q,1e-15,1-1e-15);losses.append(float(np.mean(-y*np.log(q)-(1-y)*np.log1p(-q))))
  assert offset==len(pred);cms=np.array(cms);v=metrics(cms.mean(0));np.testing.assert_allclose(v,[r[name][k][1] for k in ['precision','recall','f1']],atol=1e-10);assert abs(np.mean(losses)-r[name]['log_loss'])<1e-10
  for day in protocol['evaluation']:
   mask=np.array([x['day']==day for x in rows]);np.testing.assert_allclose(metrics(cms[mask].mean(0)),[r[name]['days'][day][k][1] for k in ['precision','recall','f1']],atol=1e-10)
  mats[name]=cms;audit[name]={'metrics':v.tolist(),'loss':float(np.mean(losses)),'all_day_metrics_verified':True,'model_hash_verified':True}
 # Independently rebuild paired intervals from per-coin confusion fractions.
 draws=np.random.default_rng(20261004).integers(0,1000,(1000,1000));delta=metrics(mats['tuned5000'][draws].mean(1).T)-metrics(mats['fixed5000'][draws].mean(1).T);paired=read(P/'paired_differences.json')
 for k,v in zip(['precision','recall','f1'],delta):np.testing.assert_allclose(np.quantile(v,[.025,.5,.975]),paired[k],atol=1e-10)
 audit.update(at=time.time(),coin_counts=dict(collections.Counter(x['day'] for x in rows)),paired_intervals_verified=True,prior_cohort_disjoint=True,exclusions=dict(collections.Counter(x['reason'] for x in read(P/'exclusions.json'))));(P/'INDEPENDENT_VERIFICATION.json').write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps(audit,indent=2))
 h={'at':time.time(),'stage':'evaluated_verified','completed':1000,'processes':[],'log_mtime':(P/'run.log').stat().st_mtime,'swap':subprocess.getoutput('sysctl vm.swapusage'),'local_free_bytes':shutil.disk_usage(P).free};(P/'health'/f'{int(time.time())}.json').write_text(json.dumps(h,indent=2))
if __name__=='__main__':main()
