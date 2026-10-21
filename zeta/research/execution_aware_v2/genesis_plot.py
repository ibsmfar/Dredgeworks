"""Plot completed Genesis execution replay; no archive or model access."""
import json
from pathlib import Path
import sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main(folder):
    folder=Path(folder);results=json.loads((folder/'results.json').read_text())
    fig,axes=plt.subplots(3,1,figsize=(12,10),sharex=True)
    starts=[]
    for key in results:
        with np.load(folder/f'{key}_timeline.npz') as z:
            if len(z['timeline']):starts.append(float(z['timeline'][0,0]))
    origin=min(starts) if starts else 0
    for key,r in results.items():
        with np.load(folder/f'{key}_timeline.npz') as z:t=z['timeline']
        if not len(t):continue
        index=np.unique(np.r_[0,np.arange(0,len(t),max(1,len(t)//15000)),len(t)-1])
        x=(t[index,0]-origin)/3600
        color='#8950b5' if r['variant']=='Zeta 2.1' else '#e83e8c'
        style='-' if r['setup_lamports_per_new_coin'] else '--'
        label=r['variant']+(' / new ATAs' if r['setup_lamports_per_new_coin'] else ' / existing ATAs')
        # Dollar displays here use common initial FX, distinct from entry-FX PnL.
        factor=r['initial_fx']/1e9
        axes[0].plot(x,t[index,3]*factor,color=color,ls=style,label=label)
        axes[1].plot(x,t[index,2],color=color,ls=style)
        dd=np.maximum.accumulate(np.r_[r['initial_sol']*1e9,t[:,5]])[1:]-t[:,5]
        axes[2].plot(x,dd[index]*factor,color=color,ls=style)
    scope='Genesis 1,000-coin cohort' if folder.name=='replay' else f'Genesis subset: {folder.name}'
    axes[0].set(ylabel='Realized net PnL ($, initial FX)',title=f'USD 1 tickets / USD 100 cash and acquisition cap / {scope}')
    axes[1].set(ylabel='Committed acquisition ($)')
    axes[2].set(ylabel='Cost-book drawdown ($)',xlabel='Hours from first admitted event')
    for ax in axes:ax.grid(alpha=.2)
    axes[0].legend();fig.tight_layout();fig.savefig(folder/'pnl_capacity_drawdown.png',dpi=160);plt.close(fig)
    lines=['# Genesis rerun: Zeta 2.1 and 2.2 barrier classifiers','',
        '$1 entries, $100 initial cash and acquisition cap; measured mean latency proxies, integer pool fees/impact and submission fees. Previously exposed coins; no retraining.','',
        '| Model / setup scenario | Closed | Net PnL (entry FX USD) | Win rate | Mean winner | Mean loser | Unresolved |',
        '|---|---:|---:|---:|---:|---:|---:|']
    def pct(v):return f'{v:.2%}' if v is not None else 'n/a'
    for key,r in results.items():
        lines.append(f"| {key} | {r['counts'].get('closed',0):,} | ${r['realized_net_usd_entry_fx']:.2f} | {pct(r['win_rate'])} | {pct(r['average_winner'])} | {pct(r['average_loser'])} | {r['unresolved_positions']} |")
    lines+=['','![Replay](pnl_capacity_drawdown.png)','',
        'Returns include AMM and network fees. Account deposits remain separate refundable cash constraints. New-ATA amounts are an explicit standard-account scenario; other account setup is unknown. Existing-account sensitivity removes those deposits. Unresolved positions retain inventory and capacity; no invented liquidation. Historical flows/features do not react to hypothetical orders. Whole-second timestamps and uncalibrated extra feed delay limit fill precision. Charts convert SOL at initial FX; table sums trade PnL at entry-day FX. Cost-book drawdown is not liquidation-equity drawdown.']
    (folder/'REPORT.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':main(sys.argv[1])
