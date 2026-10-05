"""Read-only rendering of saved feature-audit results."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap


def report(out):
    out=Path(out);r=json.loads((out/'results.json').read_text());inv=json.loads((out/'inventory.json').read_text())
    base=r['baseline']['splits']['later_validation']['scores']
    names=[n for n in r if n!='baseline'];labels=[n.replace('without_','Drop ').replace('with_lag_memory','Add explicit history').replace('_',' ') for n in names]
    fig,axes=plt.subplots(1,2,figsize=(13,5))
    for ax,metric,title in zip(axes,['log_loss','average_precision'],['Change in probability loss (positive = worse)','Change in gain average precision (positive = better)']):
        values=[r[n]['splits']['later_validation']['scores'][metric]-base[metric] for n in names]
        ax.barh(labels,values,color=['#e965a2' if n!='with_lag_memory' else '#7036b4' for n in names]);ax.axvline(0,color='#444',lw=1);ax.invert_yaxis();ax.set_title(title,fontsize=10)
    fig.suptitle('Fixed 274-tree comparisons on the same 50 later development coins')
    fig.tight_layout();fig.savefig(out/'group_effects.png',dpi=160,bbox_inches='tight');plt.close(fig)
    correlation=np.load(out/'training_spearman.npy')
    cmap=LinearSegmentedColormap.from_list('signed_pink_purple',['#dc5599','#f7f7f7','#6436ac'])
    cmap.set_bad('#dddddd')
    fig,ax=plt.subplots(figsize=(11,10));im=ax.imshow(correlation,vmin=-1,vmax=1,cmap=cmap)
    features=[v['name'] for v in inv['features']]
    ax.set_xticks(range(25),features,rotation=90,fontsize=7);ax.set_yticks(range(25),features,fontsize=7)
    ax.set_title('Active training correlations: constant-feature cells shown in gray')
    fig.colorbar(im,ax=ax,label='Spearman correlation',shrink=.7);fig.tight_layout();fig.savefig(out/'training_correlations.png',dpi=150,bbox_inches='tight');plt.close(fig)
    lines=['# Barrier model feature audit and explicit-history pilot — October 2, 2026','',
           'Same +20% before -10% within five minutes target, 200/50/50/50 chronological pilot coins, weights, original rows, tree settings and 274 rounds. Baseline reused; seven feature-group removal refits and one lag-history fit. No hyperparameter search. All data local; earlier outputs preserved.','',
           'The extra-history model adds 10 columns: the most recent available snapshots at least 30 and 60 seconds earlier, each supplying its 30-second return, buy share, transaction count, history-available flag and extra-staleness value. Lookups use complete cached histories before training subsampling. These are lagged summaries, not exact consecutive bars or a trained recurrent encoder.','',
           'All cutoffs were selected on the earlier threshold block and frozen before this audit scored later coins. Later coins were already exposed in earlier research. These results are diagnostic; no feature is automatically removed and no candidate promoted.','',
           '| Variant | Inputs | Train loss | Later loss | Later gain AP | Later precision at frozen 50% policy | Later recall | Later positive F1 |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for name,x in r.items():
        tr=x['splits']['train']['scores'];va=x['splits']['later_validation'];s=va['scores'];p=va['policies'].get('0.5')
        values=f"{p['precision'][1]:.1%} | {p['recall'][1]:.1%} | {p['f1'][1]:.3f}" if p else 'No qualifying cutoff | — | —'
        lines.append(f"| {name} | {x['features']} | {tr['log_loss']:.4f} | {s['log_loss']:.4f} | {s['average_precision']:.4f} | {values} |")
    lines+=['','The policy label 50% is its earlier development precision constraint, not a guarantee on later coins. Compare precision and recall together; a recall gain below the required precision does not satisfy that policy. AP and loss explain behavior rather than replace the gain-policy objective.','',
            '## Findings','',
            'Removing current-trade direction, size and price change caused the clearest degradation: precision/recall fell from 50.2%/44.2% to 46.4%/29.0%. This establishes group-level usefulness in this pilot, not which of the three columns supplies the benefit.',
            'Adding the 30/60-second lag summaries did not improve the pilot: precision/recall 49.0%/43.1%, versus 50.2%/44.2% for the baseline. It does not rule out a better history representation or learned encoder.',
            'Removing rolling-price summaries slightly improved AP and recall but reduced precision to 48.2%. No group has a clear deletion case under the precision-first objective. Keep the baseline pending replication.',
            'Independent sklearn loss and policy metrics reproduced for all nine variants; baseline policies matched the original. Paired whole-coin bootstrap diagnostics are saved in paired_diagnostics.json. The current-trade removal loss change was +0.02454 (95% interval +0.01557 to +0.03339). The lag-model loss change was +0.00359 (interval -0.00064 to +0.00914). These intervals condition on fitted models and selected policies, exclude new-day/model-selection uncertainty, and have no multiple-comparison correction. Both graphs were visually checked.','',
            '## Individual feature inventory','',
            'Split gain shows use during training, not causal value or incremental generalization. Constant-active features can still vary on quiet rows. Feature-level changes need follow-up drop-and-refit confirmation, especially where related columns substitute for one another.','',
            '| Feature | Group | Active missingness | Constant on active rows? | Training split-gain share |',
            '|---|---|---:|---|---:|']
    for v in inv['features']:
        lines.append(f"| {v['name']} | {v['group']} | {v['missing_active_equal_coin']:.2%} | {v['constant_active']} | {v['training_gain_share']:.2%} |")
    lines+=['','## Strong training correlations','',
            f"Descriptive sample: {inv['correlation_rows']:,} active training observations, up to 200 per coin. No labels used to select correlation pairs. Correlation alone is not grounds for deletion.",'']
    for pair in sorted(inv['high_correlation_pairs'],key=lambda x:-abs(x['spearman'])):
        lines.append(f"- {pair['a']} / {pair['b']}: {pair['spearman']:.3f}")
    if not inv['high_correlation_pairs']:lines.append('No nonconstant pairs reached absolute Spearman 0.90 on this sample.')
    lines+=['','## Limits','',
            'One seed, one fixed tree count and small chronological blocks. Dropping columns changes available substitutes and feature-subsampling realizations. A weak drop-group effect does not prove all features in that group useless; differences can also reflect optimization noise. No joint-removal fit or formal causal interpretation.',
            'Cached execution-price marks, overlapping outcomes, equal-coin weights and the final-ten-minute restriction remain. Reserved labels are unopened; no trade win rate is established. Day metrics and all supported frozen precision policies are saved in results.json.','',
            '![Group effects](group_effects.png)','', '![Training correlations](training_correlations.png)','',
            '## Memory architecture options','',
            'Explicit history: past observations -> causal lagged/decayed summaries -> LightGBM. Implemented only as the lag pilot above.',
            'Learned hybrid proposal: past sequence -> a small GRU/temporal encoder -> learned state plus current inputs -> LightGBM. Encoder fitting and tuning must stay inside chronological training folds; stack predicted scores using out-of-fold predictions. Old GRU searches remain stopped. No neural hybrid was trained in this audit.','',
            'References: [permutation-importance caveats](https://scikit-learn.org/stable/modules/permutation_importance.html), [correlated feature example](https://scikit-learn.org/stable/auto_examples/inspection/plot_permutation_importance_multicollinear.html), [lagged tree inputs](https://scikit-learn.org/stable/auto_examples/applications/plot_time_series_lagged_features.html).']
    (out/'REPORT.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':
    from .feature_audit import OUT
    report(OUT)
