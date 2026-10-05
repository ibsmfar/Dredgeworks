"""Fixed-pilot diagnostic figures and independent metric verification."""
import json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.metrics import log_loss,confusion_matrix,precision_recall_fscore_support,precision_recall_curve
from alpha.barrier_lightgbm.small_trial import weights,write
from .features import NAMES
PINK='#dc58a7';PURPLE='#7547b5'

def report(data,results,policies,model):
    from .pilot import OUT
    plt.rcParams.update({'axes.spines.top':False,'axes.spines.right':False,'figure.dpi':135})
    diagnostics={};checks=[]
    for split,d in data.items():
        a=json.loads((OUT/f'{split}_audit.json').read_text());x=d['x'];w=weights(d);w/=w.sum()
        diagnostics[split]=dict(rows=len(x),coins=len(np.unique(d['ids'])),zero_bar_coins=[r['mint'] for r in a if r['bar_origins']==0],
                               row_fraction=sum(r['bar_origins'] for r in a)/sum(r['eligible_active_origins'] for r in a),
                               positive_origin_fraction=sum(r['bar_upside_origins'] for r in a)/sum(r['eligible_upside_origins'] for r in a),
                               prevalence=float(w@d['barrier']),raw_prevalence=float(d['barrier'].mean()),
                               bar_usd_quantiles=np.quantile(x[:,3],[0,.25,.5,.75,.9,.99,1]).tolist(),
                               bar_duration_quantiles=np.quantile(x[:,6],[0,.25,.5,.75,.9,.99,1]).tolist(),
                               fraction_overshoot_2x=float((x[:,3]>=2000).mean()),fraction_no20history=float((x[:,10]<20).mean()),
                               missing_by_feature=dict(zip(NAMES,np.isnan(x).mean(0).tolist())),
                               constant_features=[NAMES[j] for j in range(x.shape[1]) if len(np.unique(x[np.isfinite(x[:,j]),j]))<=1])
        for name in ('gamma','previous'):
            p=np.load(OUT/f'{name}_{split}_predictions.npz')['p'];r=results[name][split]['scores']
            np.testing.assert_allclose(log_loss(d['barrier'],p,sample_weight=w),r['log_loss'],atol=1e-9)
            default_pred=p>=.5
            pr,re,f,_=precision_recall_fscore_support(d['barrier'],default_pred,sample_weight=w,labels=[0,1],zero_division=0)
            np.testing.assert_allclose([pr,re,f],[r['precision'],r['recall'],r['f1']],atol=1e-10)
            np.testing.assert_allclose(confusion_matrix(d['barrier'],default_pred,sample_weight=w,labels=[0,1]),r['confusion_equal_coin'],atol=1e-10)
            for floor,v in policies[name].items():
                if not v['attainable']:continue
                rr=results[name][split]['policies'][floor];pred=p>=v['cutoff']
                pr,re,f,_=precision_recall_fscore_support(d['barrier'],pred,sample_weight=w,labels=[0,1],zero_division=0)
                np.testing.assert_allclose([pr,re,f],[rr['precision'],rr['recall'],rr['f1']],atol=1e-10)
                np.testing.assert_allclose(confusion_matrix(d['barrier'],pred,sample_weight=w,labels=[0,1]),rr['confusion_equal_coin'],atol=1e-10)
            checks.append(dict(split=split,model=name,passed=True))
    write(OUT/'construction_diagnostics.json',diagnostics);write(OUT/'independent_checks.json',checks)
    hist=json.loads((OUT/'boosting_curve.json').read_text());fig,ax=plt.subplots(figsize=(8,4))
    for (split,v),color in zip(hist.items(),[PURPLE,PINK]):ax.plot(np.arange(1,275),v['binary_logloss'],label=split,color=color)
    ax.set(xlabel='Boosting round (fixed final model: 274)',ylabel='Equal-coin probability loss',title='Fit versus earlier validation — diagnostic, not round selection');ax.legend();fig.tight_layout();fig.savefig(OUT/'boosting_curve.png');plt.close(fig)
    d=data['later_validation'];w=weights(d);w/=w.sum();fig,axes=plt.subplots(1,2,figsize=(10,4))
    for name,color in [('gamma',PINK),('previous',PURPLE)]:
        p=np.load(OUT/f'{name}_later_validation_predictions.npz')['p'];pr,re,_=precision_recall_curve(d['barrier'],p,sample_weight=w)
        axes[0].plot(re,pr,label=name,color=color)
        rel=results[name]['later_validation']['scores']['reliability'];axes[1].plot([a['predicted'] for a in rel],[a['observed'] for a in rel],'.-',label=name,color=color)
    axes[0].axhline(w@d['barrier'],color='gray',ls='--',label='Gain prevalence');axes[0].set(xlabel='Gain recall',ylabel='Gain precision',title='Same bar-close moments');axes[0].legend()
    axes[1].plot([0,1],[0,1],'--',color='gray');axes[1].set(xlabel='Mean predicted probability',ylabel='Observed gain fraction',title='Calibration');axes[1].legend();fig.tight_layout();fig.savefig(OUT/'precision_calibration.png');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(9,4))
    for ax,name in zip(axes,['gamma','previous']):
        v=results[name]['later_validation']['policies'].get('0.5');label='selection 50% precision policy'
        if v is None:v=results[name]['later_validation']['scores'];label='0.5 probability cutoff (policy unattainable)'
        cm=np.array(v['confusion_equal_coin']);ax.imshow(cm,cmap='RdPu',vmin=0,vmax=1)
        for i in range(2):
            for j in range(2):ax.text(j,i,f'{cm[i,j]:.1%}',ha='center',va='center')
        ax.set(xticks=[0,1],yticks=[0,1],xticklabels=['No gain','Gain'],yticklabels=['No gain','Gain'],xlabel='Predicted',ylabel='Actual',title=f'{name}\n{label}')
    fig.tight_layout();fig.savefig(OUT/'confusion.png');plt.close(fig)
    fig,axes=plt.subplots(1,3,figsize=(12,3.6));x=d['x']
    for ax,col,title in zip(axes,[3,6,NAMES.index('seconds_20bars')],['Actual dollars per bar','Seconds per bar','Seconds across 20 bars']):
        z=x[:,col];z=z[np.isfinite(z)];ax.hist(np.log10(1+z),bins=40,color=PURPLE);ax.set(xlabel='log10(1 + value)',ylabel='Rows',title=title)
    fig.tight_layout();fig.savefig(OUT/'bar_construction.png');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(10,4));p=np.load(OUT/'gamma_later_validation_predictions.npz')['p']
    for cls,color in [(0,PURPLE),(1,PINK)]:
        m=d['barrier']==cls;axes[0].hist(p[m],weights=w[m]/w[m].sum(),bins=np.linspace(0,1,26),histtype='step',color=color,label=f'Actual {cls}')
    axes[0].set(xlabel='Gamma gain probability',ylabel='Within-class mass',title='Probability distributions');axes[0].legend()
    gain=model.feature_importance('gain');order=np.argsort(gain)[-10:];axes[1].barh(np.array(NAMES)[order],gain[order],color=PINK);axes[1].set(title='Training split gain — not causal usefulness',xlabel='Split gain');fig.tight_layout();fig.savefig(OUT/'probabilities_features.png');plt.close(fig)
    lines=['# Gamma: $1,000 atomic dollar-bar diagnostic pilot','',
           'One fixed 274-round model; same 200/50/50/50 chronological coins. No tuning, archive reads, CUSUM, Bollinger bands, or reserved evaluation. All percentages below use equal-coin weighting unless marked raw.',
           '', '## Same-origin comparison','', '| Model | Train loss | Later loss | Later AP | Gain precision | Gain recall | Gain F1 | Call coverage |','|---|---:|---:|---:|---:|---:|---:|---:|']
    for name in ('gamma','previous'):
        r=results[name]['later_validation'];v=r['policies'].get('0.5')
        tail=' | '.join(f'{v[k][1]:.3f}' for k in ('precision','recall','f1'))+f" | {v['coverage']:.3f}" if v else 'unattainable | — | — | —'
        lines.append(f"| {name} | {results[name]['train']['scores']['log_loss']:.4f} | {r['scores']['log_loss']:.4f} | {r['scores']['average_precision']:.4f} | {tail} |")
    lines+=['','Both cutoffs are separately selected on the earlier threshold cohort at the 50% precision floor, with >=20 called coins and both days. A selection precision floor does not guarantee later precision. Historical previous-model cutoffs are also preserved in results.json.',
            '',f"Train-fitted frequency baseline later loss: {results['frequency_baseline']['later_validation']['log_loss']:.4f}.",'','## Construction diagnostics','',
            '| Split | Rows | Coins with bars | Raw eligible origin fraction | Raw positive origin fraction | Bars >= $2,000 | Incomplete 20-bar history |',
            '|---|---:|---:|---:|---:|---:|---:|']
    for split,a in diagnostics.items():lines.append(f"| {split} | {a['rows']} | {a['coins']} | {a['row_fraction']:.1%} | {a['positive_origin_fraction']:.1%} | {a['fraction_overshoot_2x']:.1%} | {a['fraction_no20history']:.1%} |")
    lines+=['','Origin coverage is a count of retained snapshots, not independent trade opportunities. Repeated overlapping positive labels are not distinct profitable trades.',
            '', '## Interpretation limits','',
            '- Comparisons match prediction origins, but training rows/weighting differ. This is not an isolated proof of bar features versus time features.',
            '- All eligible bar rows are trained with equal coin mass. Previous training had capped active rows and quiet rows; Gamma has no quiet predictions.',
            '- Full 20-bar windows are required; missing history and zero-second rates stay missing. No fabricated warm-up values.',
            '- Existing labels use transaction-end execution-price proxies and exclude the last ten minutes. Internal swaps describe history, but do not become separately executable label touches.',
            '- The previous model was frozen before Gamma. These are development results, not a fresh test, trade win rate, or profitability estimate.',
            '- Single fixed seed/complexity. Boosting curves diagnose this run; no sample-size learning curve or hyperparameter sweep was performed.',
            '- Per-class F1/precision/recall, accuracy, raw/weighted confusion, probabilities, calibration, age/day/history slices, and historical policy results are in results.json.',
            '', '## Graphs','']
    for name in ['boosting_curve','precision_calibration','confusion','bar_construction','probabilities_features']:lines.append(f'![{name}]({name}.png)\n')
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')
