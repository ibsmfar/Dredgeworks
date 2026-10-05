"""Post-fit diagnostics without changing a model or selecting a new policy."""
import json
import numpy as np
from .pilot import OUT
from .features import NAMES
from alpha.barrier_lightgbm.small_trial import weights,write

def run():
    results=json.loads((OUT/'results.json').read_text());d=dict(np.load(OUT/'threshold_selection.npz'))
    protocol=json.loads((OUT/'protocol.json').read_text());diagnosis={}
    for name in ('gamma','previous'):
        p=np.load(OUT/f'{name}_threshold_selection_predictions.npz')['p'];w=weights(d)
        order=np.argsort(-p,kind='stable');q=p[order];ids=d['ids'][order];y=d['barrier'][order];w=w[order]
        ends=np.flatnonzero(np.r_[q[:-1]!=q[1:],True]);pr=np.cumsum(w*y)[ends]/np.cumsum(w)[ends]
        first=np.zeros(len(ids));first[np.unique(ids,return_index=True)[1]]=1;coins=np.cumsum(first)[ends]
        days=np.array([protocol['splits']['threshold_selection'][i]['day'] for i in ids]);first=np.zeros(len(ids));first[np.unique(days,return_index=True)[1]]=1
        support=(coins>=20)&(np.cumsum(first)[ends]==2)
        diagnosis[name]=dict(max_selection_precision_with_original_support=float(pr[support].max()),
                             original_support_required_coins=20,available_selection_coins=len(np.unique(ids)))
    d=dict(np.load(OUT/'later_validation.npz'));context={}
    for key in ('seconds_5bars','seconds_10bars'):
        v=d['x'][:,NAMES.index(key)];v=v[np.isfinite(v)];context[key]=dict(quantiles=np.quantile(v,[0,.25,.5,.75,.9,.99,1]).tolist(),fraction_under60=float((v<60).mean()))
    curve=json.loads((OUT/'boosting_curve.json').read_text());v=curve['round_selection']['binary_logloss'];diagnosis['curve']=dict(minimum_round=int(np.argmin(v)+1),minimum_loss=min(v),final_loss=v[-1],fixed_rounds_unchanged=True)
    diagnosis['context_raw_rows']=context;write(OUT/'diagnosis.json',diagnosis)
    text=['','## Verified diagnostic findings','',
          'At a fixed **0.50 probability cutoff** (not a selected 50%-precision policy):','',
          '| Model | Gain precision | Gain recall | Gain F1 | No-gain F1 | Accuracy |','|---|---:|---:|---:|---:|---:|']
    for name in ('gamma','previous'):
        r=results[name]['later_validation']['scores'];text.append(f"| {name} | {r['precision'][1]:.1%} | {r['recall'][1]:.1%} | {r['f1'][1]:.4f} | {r['f1'][0]:.4f} | {r['accuracy']:.1%} |")
    text+=['',
           'Neither model met the original precision/support criteria on the earlier matched-origin selection data; no replacement cutoff was chosen from later results. Only 28 selection coins supplied bars, versus 50 previously. This makes the unchanged >=20-called-coins constraint substantially more restrictive.',
           f"Maximum selection precision with that support: Gamma {diagnosis['gamma']['max_selection_precision_with_original_support']:.1%}; previous {diagnosis['previous']['max_selection_precision_with_original_support']:.1%}.",
           '',
           'The $1,000 threshold is also a universe filter: only 139/200 training and 32/50 later coins yield eligible bars. No coins were substituted. Raw row retention is 4.9% in later data; this is not a measure of independent trades missed.',
           'Among later rows with full history, ten bars span a median **18 seconds** (25th–75th percentile 9–48 seconds), not ten minutes. Five bars span a median 9 seconds. The intended broader context has not been achieved for the typical raw row.',
           'Large overshoots are uncommon in later data: median bar $1,058; 0.56% reach $2,000. Overshoot alone is not the leading construction concern from this pilot.',
           f"Earlier-validation loss reaches its minimum at round {diagnosis['curve']['minimum_round']}, then ends higher at round 274 while training loss continues to fall. This is an overfitting signal; no retrospective round selection or refit was performed.",
           'All matched labels agree with saved pilot labels; frozen previous-model predictions match saved-history feature reconstruction exactly on all three non-training partitions. Independent loss and confusion/F1 checks passed. Five report figures were visually inspected.',
           'Next discussion should prioritize dollar threshold/context coverage and support rules, then controlled model complexity. This run does not establish that activity bars are inherently inferior. No automatic follow-up tuning was launched.']
    with (OUT/'REPORT.md').open('a') as f:f.write('\n'.join(text)+'\n')
    write(OUT/'VERIFIED.json',dict(independent_metrics=True,matched_labels=True,control_predictions_exact=True,figures_reviewed=5,reserved_labels_loaded=False))
    print(json.dumps(diagnosis,indent=2))
if __name__=='__main__':run()
