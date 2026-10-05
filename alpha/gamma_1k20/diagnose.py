"""Post-fit diagnostics and exact control checks. No fitting or policy changes."""
import json
import numpy as np
import lightgbm as lgb
from .pilot import OUT,BASE,HISTORY
from .features import NAMES
from .verify import run as verify
from alpha.barrier_lightgbm.small_trial import write,weights

def run():
 verify();protocol=json.loads((OUT/'protocol.json').read_text());results=json.loads((OUT/'results.json').read_text())
 model=lgb.Booster(model_file=str(HISTORY/'transaction.txt'));exact=[]
 for split in ('round_selection','threshold_selection','later_validation'):
  d=dict(np.load(OUT/f'{split}.npz'));blocks=[]
  for i,row in enumerate(protocol['splits'][split]):
   z=dict(np.load(row['path']));eligible=np.flatnonzero(z['age']<row['end']-row['start']-600)
   pos=np.searchsorted(eligible,d['source_index'][d['ids']==i])
   blocks.append(np.load(HISTORY/'coins'/f"{row['mint']}.npz")['transaction'][pos])
  p=model.predict(np.concatenate(blocks));saved=np.load(OUT/f'previous_{split}_predictions.npz')['p']
  np.testing.assert_array_equal(p,saved);exact.append(split)
 d=dict(np.load(OUT/'later_validation.npz'));v=d['x'][:,NAMES.index('seconds_20bars')];v=v[np.isfinite(v)]
 curve=json.loads((OUT/'boosting_curve.json').read_text())['round_selection']['binary_logloss']
 diagnosis=dict(full_history_duration_quantiles=np.quantile(v,[0,.25,.5,.75,.9,.99,1]).tolist(),
                duration_quantile_levels=[0,.25,.5,.75,.9,.99,1],full_history_rows=len(v),
                fraction_full_history_under60=float((v<60).mean()),minimum_round=int(np.argmin(curve)+1),
                minimum_round_loss=min(curve),final_round_loss=curve[-1],exact_control_predictions=exact)
 write(OUT/'diagnosis.json',diagnosis)
 text=['','## Verified fixed-cutoff metrics','',
       'At probability >= 0.50. This is not a selected 50%-precision policy. All metrics equal-coin weighted.',
       '', '| Model | Gain precision | Gain recall | Gain F1 | Negative F1 | Accuracy |','|---|---:|---:|---:|---:|---:|']
 for name in ('gamma','previous'):
  r=results[name]['later_validation']['scores'];text.append(f"| {name} | {r['precision'][1]:.1%} | {r['recall'][1]:.1%} | {r['f1'][1]:.4f} | {r['f1'][0]:.4f} | {r['accuracy']:.1%} |")
 a=json.loads((OUT/'construction_diagnostics.json').read_text())
 text+=['',f"Twenty-bar elapsed-time median: {np.median(v):.0f}s; IQR {np.quantile(v,.25):.0f}–{np.quantile(v,.75):.0f}s (raw full-history rows).",
        f"Represented coins: {a['train']['coins']}/200 training; {a['threshold_selection']['coins']}/50 threshold selection; {a['later_validation']['coins']}/50 later. Missing coins are explicitly reported, not substituted.",
        f"Earlier-validation curve minimum: round {np.argmin(curve)+1}; the model remains fixed at 274 rounds. No tree tuning performed.",
        'Labels and frozen control predictions match exact saved-history reconstruction on all non-training splits. Default and attainable-policy precision/recall/F1/confusion and probability loss independently verified.',
        'Origins match the original $1,000 Gamma run; compare its frozen predictions directly. The 20-bar schema replaces the 5/10-bar summaries and contrasts. Longer history may span seconds or hours; $20,000 is an activity amount, not a fixed time horizon.',
        'No automatic policy relaxation, follow-up tuning, or profitability claim.']
 with (OUT/'REPORT.md').open('a') as f:f.write('\n'.join(text)+'\n')
 print(json.dumps(diagnosis,indent=2));print('\n'.join(text[:9]))
if __name__=='__main__':run()
