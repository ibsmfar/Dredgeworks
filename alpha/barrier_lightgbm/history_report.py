"""Reporting only; no model selection or fitting."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.metrics import precision_recall_curve,log_loss,precision_recall_fscore_support
from .small_trial import OUT as BASE,weights,write
from .history_trial import OUT,STAGES
COLORS=['#888888','#efa8cb','#e478b1','#c64c9b','#9850b5','#6238a4']

def report():
    r=json.loads((OUT/'results.json').read_text());d=dict(np.load(BASE/'later_validation.npz'));policy=json.loads((OUT/'frozen_policies.json').read_text())['policies'];w=weights(d,0);m=d['k']==0
    fig,axes=plt.subplots(1,2,figsize=(11,4))
    for stage,color in zip(STAGES,COLORS):
        p=np.load(OUT/f'{stage}_predictions.npz')['p'];pr,re,_=precision_recall_curve(d['barrier'][m],p[m],sample_weight=w[m]);axes[0].plot(re,pr,label=stage,color=color,lw=1.4)
        v=r[stage]['later_validation']['policies'].get('0.5')
        if v:axes[0].scatter(v['recall'][1],v['precision'][1],color=color,s=25)
        # Independent implementation of headline metrics.
        np.testing.assert_allclose(log_loss(d['barrier'][m],p[m],sample_weight=w[m]),r[stage]['later_validation']['scores']['log_loss'],atol=1e-12)
        if v:
            a,b,c,_=precision_recall_fscore_support(d['barrier'][m],p[m]>=v['cutoff'],sample_weight=w[m],zero_division=0)
            for expected,actual in [(a,v['precision']),(b,v['recall']),(c,v['f1'])]:np.testing.assert_allclose(expected,actual,atol=1e-12)
    axes[0].axhline(.5,color='#444',ls='--',lw=.7);axes[0].set(xlabel='Gain recall',ylabel='Gain precision',title='Later development: PR curves / frozen policy dots',ylim=(0,1));axes[0].legend(fontsize=7)
    for split,marker,color in [('train','o','#dc67a7'),('later_validation','s','#703bb4')]:axes[1].plot(range(6),[r[s][split]['scores']['log_loss'] for s in STAGES],marker=marker,label=split,color=color)
    axes[1].set_xticks(range(6),STAGES,rotation=30,ha='right');axes[1].set(ylabel='Probability loss',title='Training versus later development');axes[1].legend();fig.tight_layout();fig.savefig(OUT/'stage_comparison.png',dpi=150);plt.close(fig)
    fig,axes=plt.subplots(2,3,figsize=(11,7))
    for ax,stage in zip(axes.flat,STAGES):
        v=r[stage]['later_validation']['policies'].get('0.5');ax.set_title(stage)
        if not v:ax.text(.1,.5,'No qualifying policy');continue
        cm=np.array(v['confusion_equal_coin']);norm=cm/cm.sum(1,keepdims=True)
        ax.imshow(norm,vmin=0,vmax=1,cmap='RdPu')
        for i in range(2):
            for j in range(2):ax.text(j,i,f'{norm[i,j]:.1%}',ha='center',va='center',color='white' if norm[i,j]>.55 else 'black')
        ax.set_xticks([0,1],['Not gain','Gain']);ax.set_yticks([0,1],['Not gain','Gain']);ax.set_xlabel('Prediction');ax.set_ylabel('Actual')
    fig.suptitle('Row-normalized equal-coin confusion matrices: frozen 50% development policy');fig.tight_layout();fig.savefig(OUT/'confusion_matrices.png',dpi=150);plt.close(fig)
    fig,axes=plt.subplots(1,3,figsize=(13,4))
    for ax,label in zip(axes,['under2m','2to10m','over10m']):
        for stage,color in zip(STAGES,COLORS):
            v=r[stage]['later_validation']['slices'][label]['policies'].get('0.5')
            if v:ax.scatter(v['recall'][1],v['precision'][1],color=color,label=stage,s=40)
        ax.axhline(.5,color='#444',ls='--');ax.set(xlabel='Gain recall',ylabel='Gain precision',title=label,xlim=(0,1),ylim=(0,1))
    axes[-1].legend(fontsize=7);fig.tight_layout();fig.savefig(OUT/'age_precision_recall.png',dpi=150);plt.close(fig)
    fig,axes=plt.subplots(2,3,figsize=(11,6))
    for ax,stage in zip(axes.flat,STAGES):
        p=np.load(OUT/f'{stage}_predictions.npz')['p']
        for y,color in [(0,'#db67a6'),(1,'#703bb4')]:
            mm=m&(d['barrier']==y);ww=w[mm]/w[mm].sum();ax.hist(p[mm],bins=np.linspace(0,1,26),weights=ww,histtype='step',color=color,label=f'Actual {y}')
        ax.set(title=stage,xlabel='Predicted gain probability',ylabel='Within-class mass');ax.legend(fontsize=7)
    fig.tight_layout();fig.savefig(OUT/'probabilities.png',dpi=150);plt.close(fig)
    lines=['# Full-swap history experiment — October 2, 2026','','Original +20% before -10% within five minutes target; same 200/50/50/50 coins, rows, weights, fixed 274 trees and parameters. All relevant swaps replayed. No reserved labels used; later coins remain exposed development.','',
    '| Stage | Train loss | Later loss | Gain AP | Precision | Recall | Positive F1 | Call coverage |','|---|---:|---:|---:|---:|---:|---:|---:|']
    for s in STAGES:
        v=r[s]['later_validation'];pol=v['policies'].get('0.5');values=f"{pol['precision'][1]:.2%} | {pol['recall'][1]:.2%} | {pol['f1'][1]:.4f} | {pol['coverage']:.2%}" if pol else 'Unavailable | — | — | —'
        lines.append(f"| {s} | {r[s]['train']['scores']['log_loss']:.5f} | {v['scores']['log_loss']:.5f} | {v['scores']['average_precision']:.5f} | {values} |")
    lines+=['','Policy cutoffs target at least 50% precision on the separate earlier threshold block; this is not a guarantee on later coins. Per-class precision/recall/F1, accuracy, confusion counts and weighted matrices, calibration bins, probability quantiles, quiet-row diagnostics and 40/60/70% policies are in results.json. Slice weights re-equalize eligible coins within each slice.','',
    '## Age and transaction slices','','| Stage | Slice | Gain precision | Gain recall | Positive F1 | Called rows | Called coins |','|---|---|---:|---:|---:|---:|---:|']
    for s in STAGES:
        for key,val in r[s]['later_validation']['slices'].items():
            v=val['policies'].get('0.5')
            if v:lines.append(f"| {s} | {key} | {v['precision'][1]:.2%} | {v['recall'][1]:.2%} | {v['f1'][1]:.4f} | {v['called_rows']} | {v['called_coins']} |")
    lines+=['','## Definitions and limits','','transaction: replace last-swap direction and size with signed-log net USD; full-transaction price return and gap since preceding transaction. partial_history: duration-correct activity ratios, coverage, missing-buy-share/insufficient-volatility handling. momentum: non-overlapping 0–30/30–120/120–600-second price rates and contrasts. activity: all-swap volume, transaction rates, buy shares and contrasts in those segments. bands: 5/10-minute %B and bandwidth using 5-second as-of marks plus staleness/flat indicators. Exact names are in feature_names.json.',
    'All cumulative and rolling swap features use the complete decoded history before selecting prediction rows. JSONL swaps preserve signatures, chain order, side, quantities and reserve. Raw archives were only read. Existing target labels and their execution-price limitations are unchanged; intermediate intra-transaction touches are not newly introduced into targets.',
    'Single seed, fixed tree count, changed feature-subsampling realizations and bundled corrections limit attribution. More positives/calls are not automatically better. These are overlapping forecast origins, not trades. No profitability claim or automatic promotion; further chronological development confirmation is required.','',
    '![Stages](stage_comparison.png)','','![Confusions](confusion_matrices.png)','','![Age slices](age_precision_recall.png)','','![Probabilities](probabilities.png)']
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n');write(OUT/'independent_metric_checks.json',dict(variants_checked=6,loss_precision_recall_f1_reproduced=True))
    print('Report and four figures generated; independent headline metrics passed')
if __name__=='__main__':report()
