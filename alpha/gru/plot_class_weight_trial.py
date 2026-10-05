"""Pictures and factual summary from the completed class-weight trial."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'alpha/generated/class_weighted_20260930_v1'
def read(name): return json.loads((OUT/name).read_text())


def main():
    if read('status.json')['status']!='complete': raise ValueError('Trial not complete')
    scores=read('classification.json'); results=read('results.json'); probs=read('probabilities.json')
    pink,purple='#d43185','#7041b5'
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,
        'axes.spines.right':False,'axes.titleweight':'bold','figure.facecolor':'#fcfafc',
        'axes.facecolor':'#fcfafc','text.color':'#36303f','savefig.dpi':180})
    labels=['Crash\n< −20%','Down\n−20 to −5%','Flat\n−5 to +5%','Up\n+5 to +20%','Big up\n≥ +20%']
    fig,axes=plt.subplots(1,2,figsize=(14,6.5)); x=np.arange(5)
    for ax,key,title in zip(axes,('recall','precision'),('How much of each outcome did we catch?','When it chose a class, how often was it right?')):
        for name,offset,color,label in [('ordinary',-.18,purple,'Ordinary loss'),('weighted',.18,pink,'Class-weighted loss')]:
            vals=np.array(scores['test'][name]['active'][key])*100
            bars=ax.bar(x+offset,vals,.36,color=color,label=label)
            ax.bar_label(bars,labels=[f'{v:.1f}' for v in vals],padding=3,fontsize=9)
        ax.set(xticks=x,xticklabels=labels,ylim=(0,115),ylabel=key.capitalize()+' (%)',title=title)
        ax.legend(frameon=False,fontsize=10)
    fig.suptitle('Class weighting: better recognition or just more false alarms?',fontsize=21,weight='bold',x=.065,ha='left',y=.97)
    fig.text(.065,.885,'Active forecasts only · same model, data, seed and stopping rule · five-minute endpoint target',fontsize=12)
    n_up=[int(np.array(scores['test'][n]['active']['confusion_raw'])[:,4].sum()) for n in ('ordinary','weighted')]
    fig.text(.065,.035,'Reused 50-coin evaluation set; equal coin weighting. Undefined precision is shown as zero.\n'
             f'+20% precision rests on {n_up[0]:,} ordinary and {n_up[1]:,} weighted predictions; overlapping forecasts are not independent trades.',fontsize=10)
    fig.subplots_adjust(left=.065,right=.98,top=.76,bottom=.22,wspace=.25)
    fig.savefig(OUT/'class_recognition.png'); plt.close(fig)

    fig,axes=plt.subplots(1,2,figsize=(14,7)); cmap=LinearSegmentedColormap.from_list('alpha',['#fff7fc','#e698bf',purple])
    for ax,name,title in zip(axes,('ordinary','weighted'),('Ordinary loss','Class-weighted loss')):
        m=np.array(scores['test'][name]['active']['confusion_equal_coin']); m=100*m/m.sum(1,keepdims=True)
        ax.imshow(m,cmap=cmap,vmin=0,vmax=100,aspect='auto')
        for i in range(5):
            for j in range(5): ax.text(j,i,f'{m[i,j]:.1f}%',ha='center',va='center',color='white' if m[i,j]>65 else '#36303f',fontsize=11)
        ax.set(xticks=range(5),xticklabels=['Crash','Down','Flat','Up','Big up'],yticks=range(5),yticklabels=['Crash','Down','Flat','Up','Big up'],title=title,xlabel='Predicted class',ylabel='Actual class')
    fig.suptitle('Where did the predictions move?',fontsize=23,weight='bold',x=.065,ha='left',y=.97)
    fig.text(.065,.89,'Read across a row. Ideally, most of its colour sits on the diagonal.',fontsize=12)
    fig.text(.065,.035,'Active forecasts · each coin has equal mass before row normalization · rows sum to 100%.\nTop-choice confusion, not the full five-class probability distribution. Reused evaluation cohort.',fontsize=10)
    fig.subplots_adjust(left=.08,right=.98,top=.79,bottom=.19,wspace=.25)
    fig.savefig(OUT/'confusion_comparison.png'); plt.close(fig)

    lines=['# Class-weight comparison: measured results','',
        'The treatment changes training loss only. The five-minute endpoint task is unchanged.',
        'Same initialization seed, data and fitter; best checkpoint selected by the original',
        'natural-frequency validation probability loss. This is exploratory reuse, not a fresh test.','',
        '## Active evaluation observations','',
        '| Metric | Ordinary | Class-weighted |','|---|---:|---:|']
    for key in ('accuracy','cross_entropy','brier'):
        vals=[results['test'][n]['coin_mean']['active'][key] for n in ('ordinary','weighted')]
        lines.append(f'| {key} | {vals[0]:.6f} | {vals[1]:.6f} |')
    for key in ('macro_f1','balanced_accuracy'):
        vals=[scores['test'][n]['active'][key] for n in ('ordinary','weighted')]
        lines.append(f'| {key} | {vals[0]:.6f} | {vals[1]:.6f} |')
    lines+=['','## Every class (active evaluation, equal-coin weighting)','',
        '| Class | Ordinary precision / recall / F1 | Weighted precision / recall / F1 |','|---|---:|---:|']
    for i,label in enumerate(['<-20%','[-20,-5)%','[-5,+5)%','[+5,+20)%','>=+20%']):
        cells=[' / '.join(f'{100*scores["test"][n]["active"][k][i]:.2f}%' for k in ('precision','recall','f1')) for n in ('ordinary','weighted')]
        lines.append(f'| {label} | {cells[0]} | {cells[1]} |')
    lines+=['',f'Raw +20% top-choice prediction counts: ordinary {n_up[0]}, weighted {n_up[1]}.',
            'These counts matter when interpreting precision; adjacent forecasts overlap.']
    for n in ('ordinary','weighted'):
        raw=np.array(scores['test'][n]['active']['confusion_raw'])
        lines.append(f'{n}: {raw[4,4]} correct out of {raw[:,4].sum()} raw +20% predictions; '
                     f'{raw[:,4].sum()-raw[4,4]} false positives. Raw counts do not apply equal-coin weighting.')
    lines+=['','## Upside probability quality (>=20%, active evaluation)','',
        '| Metric | Ordinary | Class-weighted |','|---|---:|---:|']
    for key in ('mean_forecast','observed_rate','binary_brier','binary_log_loss','roc_auc','average_precision','binned_calibration_error'):
        vals=[probs['test'][n]['active'][key] for n in ('ordinary','weighted')]
        lines.append(f'| {key} | {vals[0]:.6f} | {vals[1]:.6f} |')
    lines+=['','## Training treatment','',
        f'Class factors (bucket order): {read("protocol.json")["class_multipliers"]}.',
        f'Best epoch: {read("weighted_gru/summary.json")["best_epoch"]}; total epochs: {read("weighted_gru/summary.json")["epochs"]}.',
        'Each coin and active/quiet group retains its original total loss mass.',
        'Factors are estimated from training only; validation/test scoring is not class-weighted.',
        'Existing ordinary checkpoint is unchanged and its original evaluation report reproduces exactly.','',
        '## Limitations','',
        'One seed, one moderate weighting formula, one training date. No CV or hyperparameter search.',
        'A result on this treatment is not a verdict on every imbalance method. No probability',
        'recalibration, trading threshold, barrier target, path audit, execution or PnL was tested.',
        'Overlapping labels and coins on the same date are dependent. Increased minority predictions',
        'must be judged alongside false positives, probability quality, and future untouched dates.','',
        'Validation, quiet, raw confusion counts, per-coin metrics and calibration bins are in',
        '`results.json`, `classification.json`, and `probabilities.json` in this directory.','']
    (OUT/'RESULTS.md').write_text('\n'.join(lines))
    print(OUT)


if __name__=='__main__': main()
