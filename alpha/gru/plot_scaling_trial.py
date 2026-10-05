"""Render completed scaling experiment from persisted metrics, never train."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'alpha/generated/scaling_20260930_v1'
def read(n): return json.loads((OUT/n).read_text())

def main():
    if read('status.json')['status']!='complete': raise ValueError('Run not complete')
    scores=read('classification.json'); results=read('results.json'); probs=read('probabilities.json')
    purple,pink='#7041b5','#d43185'
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,'axes.spines.right':False,
                        'axes.titleweight':'bold','figure.facecolor':'#fcfafc','axes.facecolor':'#fcfafc','savefig.dpi':180})
    fig,axes=plt.subplots(1,2,figsize=(14,6.5)); labels=['Crash','Down','Flat','Up','Big up']; x=np.arange(5)
    for ax,key,title in zip(axes,('recall','precision'),('How much of each outcome did we catch?','When it chose a class, how often was it right?')):
        for n,offset,col,label in [('ordinary',-.18,purple,'Existing transforms'),('standardized',.18,pink,'Plus standardization')]:
            vals=100*np.array(scores['test'][n]['active'][key]); bars=ax.bar(x+offset,vals,.36,color=col,label=label)
            ax.bar_label(bars,labels=[f'{v:.1f}' for v in vals],padding=3,fontsize=9)
        ax.set(xticks=x,xticklabels=labels,ylim=(0,115),title=title,ylabel=key.capitalize()+' (%)')
        ax.legend(frameon=False,fontsize=10)
    counts=[int(np.array(scores['test'][n]['active']['confusion_raw'])[:,4].sum()) for n in ('ordinary','standardized')]
    fig.suptitle('Did input scaling help the GRU?',fontsize=24,weight='bold',x=.065,ha='left',y=.97)
    fig.text(.065,.885,'Same data, model, seed, loss and selection rule. Only continuous-input standardization changed.',fontsize=12)
    fig.text(.065,.035,'Active forecasts · equal coin weighting · reused 50-coin evaluation set. Undefined precision is zero.\n'
        f'+20% precision rests on {counts[0]:,} original and {counts[1]:,} standardized predictions; overlapping forecasts are not independent trades.',fontsize=10)
    fig.subplots_adjust(left=.065,right=.98,top=.76,bottom=.20,wspace=.25)
    fig.savefig(OUT/'class_recognition.png'); plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(13,6.5))
    histories=[json.loads((ROOT/'alpha/generated/quiet_20260929_v1/gru/history.json').read_text()),read('standardized_gru/history.json')]
    for h,col,label in zip(histories,(purple,pink),('Existing transforms','Plus standardization')):
        axes[0].plot([r['epoch'] for r in h],[r['validation']['coin_mean']['weighted']['cross_entropy'] for r in h],color=col,lw=2.5,label=label)
    axes[0].set(title='Learning curves',xlabel='Passes through 100 training coins',ylabel='Validation probability error ↓')
    axes[0].legend(frameon=False); axes[0].grid(axis='y',alpha=.15)
    vals=[results['test'][n]['coin_mean']['active']['cross_entropy'] for n in ('ordinary','standardized')]
    bars=axes[1].bar(['Existing\ntransforms','Plus\nstandardization'],vals,color=[purple,pink],width=.55)
    axes[1].bar_label(bars,fmt='%.3f',padding=5)
    axes[1].set(title='Probability quality on active evaluation',ylabel='Cross-entropy ↓',ylim=(0,max(vals)*1.18))
    fig.suptitle('Scaling: training progress and probability quality',fontsize=22,weight='bold',x=.065,ha='left',y=.97)
    fig.text(.065,.885,'Lower error is better. This checks the entire five-bucket distribution—not just the top choice.',fontsize=12)
    fig.text(.065,.035,'Left: validation 80/20 active/quiet loss. Right: active-only evaluation, equal coin weighting.\nExploratory reused cohort; no trading or profit assessment.',fontsize=10)
    fig.subplots_adjust(left=.09,right=.97,top=.77,bottom=.21,wspace=.3)
    fig.savefig(OUT/'learning_comparison.png'); plt.close(fig)
    lines=['# Scaling-only comparison','', '| Active evaluation metric | Ordinary | Standardized |','|---|---:|---:|']
    for key in ('accuracy','cross_entropy','brier'):
        v=[results['test'][n]['coin_mean']['active'][key] for n in ('ordinary','standardized')]
        lines.append(f'| {key} | {v[0]:.6f} | {v[1]:.6f} |')
    for key in ('macro_f1','balanced_accuracy'):
        v=[scores['test'][n]['active'][key] for n in ('ordinary','standardized')]
        lines.append(f'| {key} | {v[0]:.6f} | {v[1]:.6f} |')
    lines+=['','| Class | Ordinary precision / recall / F1 | Standardized precision / recall / F1 |','|---|---:|---:|']
    for i,label in enumerate(labels):
        v=[' / '.join(f'{100*scores["test"][n]["active"][k][i]:.2f}%' for k in ('precision','recall','f1')) for n in ('ordinary','standardized')]
        lines.append(f'| {label} | {v[0]} | {v[1]} |')
    lines+=['','| Upside probability metric | Ordinary | Standardized |','|---|---:|---:|']
    for key in ('mean_forecast','observed_rate','binary_brier','binary_log_loss','roc_auc','average_precision','binned_calibration_error'):
        v=[probs['test'][n]['active'][key] for n in ('ordinary','standardized')]
        lines.append(f'| {key} | {v[0]:.6f} | {v[1]:.6f} |')
    for n in ('ordinary','standardized'):
        c=np.array(scores['test'][n]['active']['confusion_raw'])
        lines+=['',f'{n}: {c[:,4].sum()} raw +20% predictions, {c[4,4]} correct and {c[:,4].sum()-c[4,4]} false.']
    lines+=['','Raw counts and coin-weighted percentages use different weighting. Adjacent forecasts overlap.',
            'One seed, reused cohort, no fresh test or profitability claim. Scaler fitted on training only.',
            'Full validation/quiet metrics and per-coin results are in results.json, classification.json and probabilities.json.','']
    (OUT/'RESULTS.md').write_text('\n'.join(lines))
    print(OUT)

if __name__=='__main__': main()
