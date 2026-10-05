"""Compare frozen original 5/10-bar Gamma with this 20-bar run on identical rows."""
import json
import numpy as np
from .pilot import OUT,ROOT
from alpha.barrier_lightgbm.small_trial import write

def run():
 old=ROOT/'alpha/generated/gamma_20261003_v1'
 results=json.loads((OUT/'results.json').read_text());original=json.loads((old/'results.json').read_text())
 d=dict(np.load(OUT/'later_validation.npz'));previous=dict(np.load(old/'later_validation.npz'))
 for k in ('ids','source_index','age','barrier'):np.testing.assert_array_equal(d[k],previous[k])
 models={'5/10 bars':original['gamma'],'20 bars':results['gamma']};loss=[]
 for root in (old,OUT):
  p=np.clip(np.load(root/'gamma_later_validation_predictions.npz')['p'],1e-15,1-1e-15)
  l=-d['barrier']*np.log(p)-(1-d['barrier'])*np.log1p(-p)
  loss.append(np.array([l[d['ids']==i].mean() for i in np.unique(d['ids'])]))
 diff=loss[1]-loss[0];rng=np.random.default_rng(914);samples=rng.integers(0,len(diff),(2000,len(diff)))
 interval=dict(mean=float(diff.mean()),interval95=np.quantile(diff[samples].mean(1),[.025,.975]).tolist(),note='Paired whole-coin bootstrap, fixed models; excludes training/day/selection uncertainty.')
 write(OUT/'comparison.json',dict(models={k:{s:v[s]['scores'] for s in ('train','later_validation')} for k,v in models.items()},loss_20_minus_original=interval))
 lines=['','## Direct comparison with original $1,000 Gamma','',
        'Exactly the same origins, labels, equal-coin weights and tree settings. Fixed 0.50 probability cutoff for both; this is not a selected precision policy.',
        '', '| History | Train loss | Later loss | Gain AP | Gain precision | Recall | F1 |','|---|---:|---:|---:|---:|---:|---:|']
 for name,v in models.items():
  r=v['later_validation']['scores'];lines.append(f"| {name} | {v['train']['scores']['log_loss']:.4f} | {r['log_loss']:.4f} | {r['average_precision']:.4f} | {r['precision'][1]:.1%} | {r['recall'][1]:.1%} | {r['f1'][1]:.4f} |")
 lines+=['',f"20-bar minus original probability loss: {interval['mean']:.4f}; paired coin 95% interval {interval['interval95']}. Negative favors 20 bars.",
         'The input schema changes: one 20-bar summary replaces both 5/10-bar summaries and their contrasts. This is not adding a 20-bar feature to an otherwise identical schema; feature subsampling also changes. No next model automatically selected or tuned.']
 with (OUT/'REPORT.md').open('a') as f:f.write('\n'.join(lines)+'\n')
 print('\n'.join(lines))
if __name__=='__main__':run()
