"""Render saved experiment results only; never load or train a model."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / 'alpha/generated/quiet_20260929_v1'
OUT = ROOT / 'alpha/generated/experiment_pictures_20260930'
OUT.mkdir(exist_ok=True)
def read(p): return json.loads(p.read_text())
test = read(RUN / 'test_report.json')
audit = read(ROOT / 'alpha/generated/quiet_probability_audit_20260930_v1/report.json')
pink, purple, gray = '#d43185', '#7041b5', '#8c929f'
plt.rcParams.update({'font.family':'DejaVu Sans', 'font.size':12,
    'axes.spines.top':False,'axes.spines.right':False,'axes.titleweight':'bold',
    'figure.facecolor':'#fcfafc','axes.facecolor':'#fcfafc', 'axes.labelcolor':'#36303f',
    'text.color':'#36303f','xtick.color':'#36303f','ytick.color':'#36303f',
    'savefig.dpi':180})
def finish(fig, title, subtitle, footer, name):
    fig.suptitle(title,x=.065,y=.98,ha='left',fontsize=23,weight='bold')
    fig.text(.065,.915,subtitle,fontsize=12)
    fig.text(.065,.025,footer,fontsize=10,color='#68616e')
    fig.subplots_adjust(left=.09,right=.96,top=.79,bottom=.19,wspace=.36)
    if name == '02_confusion.png':
        fig.subplots_adjust(left=.23)
    fig.savefig(OUT/name)
    plt.close(fig)

fig, axes = plt.subplots(1,2,figsize=(13,6.5))
for name,color,label in [('gru',pink,'GRU · sequence memory'),('mlp',purple,'MLP · no sequence memory')]:
    hist=read(RUN/name/'history.json')
    xs=[r['epoch'] for r in hist]
    ys=[r['validation']['coin_mean']['weighted']['cross_entropy'] for r in hist]
    axes[0].plot(xs,ys,color=color,lw=2.6,label=label)
    best=read(RUN/name/'summary.json')['best_epoch']
    axes[0].scatter(best,ys[xs.index(best)],color=color,s=90,edgecolor='white',zorder=4)
axes[0].set(title='Practice helped on validation',xlabel='Passes through all 100 training coins',ylabel='Probability error (cross-entropy) ↓')
axes[0].legend(fontsize=10,frameon=False)
axes[0].grid(axis='y',alpha=.15)
names=['activity_constant','mlp','gru']; labels=['Constant\nbaseline','MLP','GRU']
values=[test[n]['coin_mean']['active']['cross_entropy'] for n in names]
bars=axes[1].bar(labels,values,color=[gray,purple,pink],width=.6)
axes[1].bar_label(bars,fmt='%.3f',padding=5)
axes[1].set(title='GRU wins overall on active forecasts',ylabel='Five-bucket probability error ↓',ylim=(0,1.5))
axes[1].grid(axis='y',alpha=.15)
finish(fig,'1 / It learned something — not everything',
       'Latest quiet-aware experiment · dots mark the saved best validation models',
       'Left: 80% active / 20% quiet loss. Right: active only, reused 50-coin test cohort. Equal coin weighting.\nLower error is better. These are forecasts, not trading profits.', '01_learning.png')

# Give every coin equal mass before row-normalizing the confusion matrix.
matrix=np.zeros((5,5))
for row in test['gru']['per_coin'].values():
    c=np.array(row['active']['confusion'],dtype=float)
    if c.sum(): matrix+=c/c.sum()
matrix=100*matrix/matrix.sum(axis=1,keepdims=True)
labels=['Crash\n< −20%','Down\n−20 to −5%','Flat\n−5 to +5%','Up\n+5 to +20%','Big up\n≥ +20%']
fig,ax=plt.subplots(figsize=(10,7.8))
cmap=LinearSegmentedColormap.from_list('alpha',['#fff7fc','#e698bf',purple])
ax.imshow(matrix,cmap=cmap,vmin=0,vmax=100,aspect='auto')
for i in range(5):
    for j in range(5):
        v=matrix[i,j]
        label='<0.1%' if 0<v<.1 else f'{v:.1f}%'
        ax.text(j,i,label,ha='center',va='center',fontsize=14,color='white' if v>65 else '#36303f')
ax.set_xticks(range(5),labels); ax.set_yticks(range(5),labels)
ax.set_xlabel('The GRU’s most likely answer',labelpad=12)
ax.set_ylabel('What actually happened five minutes later',labelpad=12)
finish(fig,'2 / It mostly answers “crash” or “flat”',
       'Read across each row: where did those actual outcomes get classified?',
       'Active forecasts only · reused 50-coin test cohort · each coin gets equal weight before row normalization.\nEach row sums to 100%. This shows the top choice, not the full probability distribution.', '02_confusion.png')
fig,axes=plt.subplots(1,2,figsize=(13,6.5))
for name,color,label in [('gru',pink,'GRU'),('mlp',purple,'MLP')]:
    vals=[audit[s]['active'][name]['roc_auc'] for s in ['validation','test']]
    axes[0].plot([0,1],vals,'o-',color=color,lw=3,ms=9,label=label)
    for i,v in enumerate(vals): axes[0].annotate(f'{v:.3f}',(i,v),xytext=(10,7),textcoords='offset points',color=color)
axes[0].axhline(.5,color=gray,ls='--',label='No ranking skill')
axes[0].set(xticks=[0,1],xticklabels=['Validation','Reused test'],xlim=(-.15,1.35),ylim=(.46,.73),
            title='Upside ranking did not hold up for GRU',ylabel='Ranking score (ROC AUC) ↑')
axes[0].legend(frameon=False,fontsize=10)
bins=audit['test']['active']['gru']['bins'][:4]
x=np.arange(4); width=.34
for offset,key,color,label in [(-width/2,'mean_forecast',pink,'GRU predicted chance'),(width/2,'observed_rate',purple,'Actual frequency')]:
    bars=axes[1].bar(x+offset,[b[key]*100 for b in bins],width,color=color,label=label)
    axes[1].bar_label(bars,fmt='%.1f%%',padding=4,fontsize=10)
axes[1].set(xticks=x,xticklabels=['0–5%','5–10%','10–15%','15–20%'],ylim=(0,23),
            title='Its probability numbers are unreliable',xlabel='GRU’s predicted chance of a ≥20% rise',ylabel='Chance of a ≥20% rise (%)')
axes[1].legend(frameon=False,fontsize=10,loc='upper left')
finish(fig,'3 / Better overall ≠ reliable upside predictions',
       'Now ask only: will the recorded price rise at least 20% over the next five minutes?',
       'Active forecasts · equal coin weighting · previously used evaluation cohort, not a fresh final test.\nRight: >20% forecasts omitted from bars because only 46 observations support that sparse tail.', '03_upside.png')
print(OUT)
