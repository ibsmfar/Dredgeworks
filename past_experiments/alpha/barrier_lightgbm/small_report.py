"""Reporting for the bounded +20%/-10% pilot; reads local saved outputs only."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from sklearn.metrics import precision_recall_curve
from .small_trial import weights

COLORS = {'endpoint':'#e45b9b', 'barrier':'#733cba'}
NAMES = {'endpoint':'Endpoint-trained', 'barrier':'Barrier-trained'}
CMAP = LinearSegmentedColormap.from_list('pink_purple', ['#fff5fa','#efa3c9','#af62b3','#54258b'])


def report(out):
    out = Path(out); plots = out / 'plots'; plots.mkdir(exist_ok=True)
    results = json.loads((out/'results.json').read_text())
    policies = json.loads((out/'frozen_policies.json').read_text())['policies']
    fits = {name:json.loads((out/f'{name}_fit.json').read_text()) for name in COLORS}
    pred = {name:dict(np.load(out/f'{name}_later_validation_predictions.npz')) for name in COLORS}
    plt.rcParams.update({'font.size':10, 'axes.spines.top':False, 'axes.spines.right':False})
    def save(fig, name):
        fig.tight_layout(); fig.savefig(plots/f'{name}.png', dpi=160, bbox_inches='tight'); plt.close(fig)

    fig, axes = plt.subplots(1,2,figsize=(11,4))
    for ax,(name,f) in zip(axes,fits.items()):
        for split,style in [('train','-'),('round_selection','--')]:
            curve=f['history'][split]['active_log_loss']
            ax.plot(np.arange(1,len(curve)+1),curve,style,color=COLORS[name],label=split.replace('_',' '))
        ax.axvline(f['selected_round'],color='#555',lw=1,alpha=.6)
        ax.set(title=f"{NAMES[name]}: selected {f['selected_round']} rounds",xlabel='Boosting round',ylabel='Own-target probability loss')
        ax.legend()
    save(fig,'learning_curves')

    fig,axes=plt.subplots(1,2,figsize=(11,4))
    for ax,target in zip(axes,['endpoint','barrier']):
        for name,d in pred.items():
            m=d['k']==0; w=weights(d,0)[m]
            precision,recall,_=precision_recall_curve(d[target][m],d['p'][m],sample_weight=w)
            ap=results[name]['later_validation']['cross_target'][target]['average_precision']
            ax.plot(recall,precision,color=COLORS[name],label=f'{NAMES[name]} AP={ap:.3f}')
        base=np.average(d[target][m],weights=w)
        ax.axhline(base,color='#777',ls=':',label=f'Positive frequency {base:.1%}')
        ax.set(title=f'Same outcome: {target}',xlabel='Recall',ylabel='Precision',xlim=(0,1),ylim=(0,1))
        ax.legend(fontsize=8)
    fig.suptitle('50 later development coins: active equal-coin weights',y=1.04)
    save(fig,'matched_precision_recall')

    fig,axes=plt.subplots(1,2,figsize=(10,4))
    for ax,name in zip(axes,COLORS):
        value=results[name]['later_validation']['cross_target']['barrier']['policies'].get('0.5')
        if value is None:
            ax.text(.5,.5,'50% development precision\nnot attained with required support',ha='center',va='center'); ax.axis('off'); continue
        cm=np.array(value['confusion_equal_coin']); cm=np.divide(cm,cm.sum(1,keepdims=True),out=np.zeros_like(cm),where=cm.sum(1,keepdims=True)>0)
        ax.imshow(cm,cmap=CMAP,vmin=0,vmax=1)
        raw=np.array(value['confusion_counts'])
        for i in range(2):
            for j in range(2):ax.text(j,i,f'{cm[i,j]:.1%}\n(n={raw[i,j]:,})',ha='center',va='center',color='white' if cm[i,j]>.6 else '#222')
        ax.set(xticks=[0,1],yticks=[0,1],xticklabels=['No call','Gain call'],yticklabels=['Not upside first','Upside first'],xlabel='Frozen prediction',ylabel='Observed outcome',title=NAMES[name])
    fig.suptitle('Barrier outcome at frozen 50% policies\nRow percentages: equal-coin weights; n: raw overlapping origins',y=1.08)
    save(fig,'confusion_matrices')

    fig,axes=plt.subplots(1,2,figsize=(11,4))
    for ax,name in zip(axes,COLORS):
        d=pred[name]; m=d['k']==0; w=weights(d,0)
        for truth,color in [(0,'#eaa0c8'),(1,'#733cba')]:
            mask=m&(d['barrier']==truth)
            if mask.any():ax.hist(d['p'][mask],bins=np.linspace(0,1,26),weights=w[mask]/w[mask].sum(),alpha=.6,color=color,label=['Not upside first','Upside first'][truth])
        policy=policies[name]['barrier']['0.5']
        if policy['attainable']:ax.axvline(policy['cutoff'],color='#333',ls='--',label='Frozen 50% policy')
        ax.set(title=NAMES[name],xlabel='Model score (own target)',ylabel='Fraction within true barrier class',xlim=(0,1)); ax.legend(fontsize=8)
    save(fig,'probability_distributions')

    fig,axes=plt.subplots(1,2,figsize=(11,4))
    for name in COLORS:
        r=results[name]['later_validation']['own_target']['active']; rel=r['reliability']
        axes[0].plot([v['predicted'] for v in rel],[v['observed'] for v in rel],'o-',color=COLORS[name],label=NAMES[name])
        f=r['f1']; axes[1].bar(np.arange(2)+(-.18 if name=='endpoint' else .18),f,width=.36,color=COLORS[name],label=NAMES[name])
    axes[0].plot([0,1],[0,1],':',color='#666');axes[0].set(xlabel='Mean forecast probability',ylabel='Observed own-target frequency',title='Own-target reliability',xlim=(0,1),ylim=(0,1));axes[0].legend()
    axes[1].set(xticks=[0,1],xticklabels=['Negative','Positive'],ylabel='F1 at score 0.5',ylim=(0,1),title='Own targets differ: descriptive only');axes[1].legend()
    save(fig,'calibration_and_class_f1')

    lines=['# Small +20% / -10% LightGBM comparison — October 2, 2026','',
           'Two fixed-parameter binary models; 25 unchanged inputs. Local numeric caches only; no archive access.',
           '200 fit coins (Aug 10–17), 50 round-selection coins (Aug 19–20), 50 threshold-selection coins (Aug 22–23), and 50 later development coins (Aug 25–28). Chronological history gaps checked.',
           'The later coins were untouched by selection in this pilot but were exposed in previous experiments. Reserved evaluation remains unopened. Scores are active equal-coin unless indicated; repeated origins are not independent trades.','',
           '## Matched outcome: +20% before -10% within 300 seconds','',
           'Both models below are judged on the SAME barrier outcome. Cutoffs separately maximize recall at >=50% precision on the threshold-development block, requiring at least 20 called coins and both days. Cutoffs are frozen before later validation; 50% is a research benchmark, not a profitability threshold.','',
           '| Training target | Rounds | Barrier AP | Later precision | Later recall | Positive F1 | Called rows / coins | Coverage |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for name in COLORS:
        r=results[name]['later_validation']['cross_target']['barrier']; v=r['policies'].get('0.5')
        if v:
            lines.append(f"| {NAMES[name]} | {fits[name]['selected_round']} | {r['average_precision']:.3f} | {v['precision'][1]:.1%} | {v['recall'][1]:.1%} | {v['f1'][1]:.3f} | {v['called_rows']:,} / {v['called_coins']} | {v['coverage']:.1%} |")
        else:lines.append(f"| {NAMES[name]} | {fits[name]['selected_round']} | {r['average_precision']:.3f} | No qualifying development cutoff | — | — | — | — |")
    measured=results['barrier']['later_validation']['cross_target']['barrier']['policies'].get('0.5')
    if measured:
        interval=measured['coin_bootstrap']['precision_95']
        daily=[v['barrier_at_frozen_50_policy']['precision'][1] for key,v in results['barrier']['later_validation']['slices'].items() if key.startswith('2026')]
        lines+=['',f"At the 50% development policy, later barrier-model precision varies from {min(daily):.1%} to {max(daily):.1%} across the four dates. Its whole-coin bootstrap interval is {interval[0]:.1%}–{interval[1]:.1%}; this does not capture uncertainty from new market days or establish a reliable 50% population precision floor.",
                '', 'Round selection chose 22 trees for the endpoint model and 274 for the barrier model. This compares two target-training procedures with identical maximum rounds and selection rules; it does not isolate the label change at an identical fitted tree count.']
    lines+=['','## Own-target diagnostics at score 0.5','',
            'These labels differ, so comparing their F1 or prevalence does not establish improved prediction of the same event. The matched-outcome table above compares both procedures on the same event.','',
            '| Model | Split | Positive prevalence | Accuracy | Positive precision | Positive recall | Positive F1 | Negative F1 | Log loss |',
            '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for name in COLORS:
        for split in ('train','round_selection','threshold_selection','later_validation'):
            r=results[name][split]['own_target']['active']
            lines.append(f"| {NAMES[name]} | {split} | {r['prevalence']:.1%} | {r['accuracy']:.1%} | {r['precision'][1]:.1%} | {r['recall'][1]:.1%} | {r['f1'][1]:.3f} | {r['f1'][0]:.3f} | {r['log_loss']:.4f} |")
    lines+=['','## Frozen precision policies: common barrier outcome','',
            '| Model | Development precision floor | Cutoff | Development precision / recall | Later precision / recall | Later called coins |',
            '|---|---:|---:|---:|---:|---:|']
    for name in COLORS:
        for floor,policy in policies[name]['barrier'].items():
            if not policy['attainable']:
                lines.append(f'| {NAMES[name]} | {float(floor):.0%} | Unattainable with support | — | — | — |');continue
            a=policy['development']; b=results[name]['later_validation']['cross_target']['barrier']['policies'][floor]
            lines.append(f"| {NAMES[name]} | {float(floor):.0%} | {policy['cutoff']:.4f} | {a['precision'][1]:.1%} / {a['recall'][1]:.1%} | {b['precision'][1]:.1%} / {b['recall'][1]:.1%} | {b['called_coins']} |")
    lines+=['','## Limitations and verification','',
            '- Labels use float32 relative execution-price marks from a coverage-safe cached prefix; each history’s final ten minutes is excluded. No fresh raw-price/economic-price verification or executable PnL.',
            '- No new features, row-sampling changes, class weights, or hyperparameter search. Boosting-round selection is on a separate earlier block.',
            '- Negative barrier outcomes retain downside-first versus timeout. Detailed active/quiet metrics, raw/equal-coin confusion matrices, Brier, ROC AUC/AP, probability summaries, day/age slices, and 500 whole-coin bootstrap intervals are in results.json. Four validation days cannot establish broad regime robustness.',
            '- Both scores are compared against both outcomes. Cross-target score ranking is meaningful; probabilities/log loss are assessed against each model’s own target.',
            '- Model reload equality, brute-force first-touch checks, source-cache hashes, chronological gaps, and the reserved-label guard are verified.','',
            '## Graphs','']
    for name in ('learning_curves','matched_precision_recall','confusion_matrices','probability_distributions','calibration_and_class_f1'):
        lines.append(f'![{name}](plots/{name}.png)\n')
    (out/'REPORT.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':
    from .small_trial import OUT
    report(OUT)
