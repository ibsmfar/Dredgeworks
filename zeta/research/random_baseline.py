"""Frozen-score, nonoverlapping top-100 versus random selection diagnostic."""
import bisect
import hashlib
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT/'alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1'
HISTORY = ROOT/'alpha/generated/barrier_history_20261002_v1'
OUT = ROOT/'alpha/generated/zeta_random_baseline_20261003_v1'

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def select(order, ids, age, n=100):
    chosen, times = [], {}
    for j in order:
        t = float(age[j]); ts = times.setdefault(int(ids[j]), [])
        k = bisect.bisect_left(ts, t)
        if (k and t-ts[k-1] <= 300) or (k < len(ts) and ts[k]-t <= 300):
            continue
        ts.insert(k, t); chosen.append(int(j))
        if len(chosen) == n:
            return np.array(chosen)
    raise ValueError(f'Only {len(chosen)} spaced origins available')

def main():
    OUT.mkdir(exist_ok=False)
    d = dict(np.load(BASE/'later_validation.npz'))
    p = np.load(HISTORY/'transaction_predictions.npz')['p']
    rows = json.loads((BASE/'protocol.json').read_text())['splits']['later_validation']
    frozen = json.loads((ROOT/'alpha/zeta/BASELINE.json').read_text())
    assert digest(HISTORY/'transaction.txt') == frozen['model_sha256']
    assert digest(BASE/'later_validation.npz') == json.loads((BASE/'later_validation_data.json').read_text())['sha256']
    assert len(p) == len(d['barrier']) and np.isfinite(p).all()
    protocol = dict(target='+20% before -10% within 300 seconds', picks=100, repetitions=1000, seed=20261003,
        spacing='Strictly more than 300 seconds within each coin for model and random; inclusive label endpoints do not overlap',
        selection='Greedy descending frozen score; ties by saved row order. Random uses random row priorities with identical spacing.',
        population='Active transaction origins only, unweighted selected counts. Random may select different coins from the same eligible universe.',
        blocks=[['2026-08-25','2026-08-26'], ['2026-08-27','2026-08-28']],
        limitations='Already exposed development coins, not fresh test. Retrospective top-100 ranking, not an executable live cutoff policy. No fees/slippage. Random interval is not uncertainty on model precision. Coins/days remain correlated.',
        model_sha256=digest(HISTORY/'transaction.txt'), data_sha256=digest(BASE/'later_validation.npz'),
        predictions_sha256=digest(HISTORY/'transaction_predictions.npz'), code_sha256=digest(Path(__file__)))
    (OUT/'protocol.json').write_text(json.dumps(protocol, indent=2))
    # Verify saved prediction alignment against the frozen model and exact cached matrices.
    import lightgbm as lgb
    pieces=[]
    for i,row in enumerate(rows):
        x=np.load(HISTORY/'coins'/f"{row['mint']}.npz")['transaction']
        assert len(x)==int((d['ids']==i).sum())
        pieces.append(x)
    q=lgb.Booster(model_file=str(HISTORY/'transaction.txt')).predict(np.concatenate(pieces), num_threads=2)
    np.testing.assert_allclose(p,q,rtol=0,atol=1e-12)
    rng=np.random.default_rng(protocol['seed']); results=[]
    fig,axes=plt.subplots(1,2,figsize=(11,4.2))
    for ax,days in zip(axes,protocol['blocks']):
        coinids=[i for i,row in enumerate(rows) if row['day'] in days]
        eligible=np.flatnonzero((d['k']==0)&np.isin(d['ids'],coinids))
        order=eligible[np.argsort(-p[eligible],kind='stable')]
        top=select(order,d['ids'],d['age']); success=int(d['barrier'][top].sum())
        counts=[]
        for _ in range(protocol['repetitions']):
            pick=select(rng.permutation(eligible),d['ids'],d['age'])
            counts.append(int(d['barrier'][pick].sum()))
        counts=np.array(counts)
        for c in np.unique(d['ids'][top]):
            assert np.all(np.diff(np.sort(d['age'][top[d['ids'][top]==c]]))>300)
        record=dict(days=days,eligible_coins=len(coinids),eligible_rows=len(eligible),model_successes=success,
            model_selected_coins=len(np.unique(d['ids'][top])),random_mean=float(counts.mean()),
            random_central95=np.quantile(counts,[.025,.975]).tolist(),random_min=int(counts.min()),random_max=int(counts.max()),
            random_runs_at_least_model=int((counts>=success).sum()),random_success_counts=counts.tolist(),
            model_picks=[dict(row=int(j),mint=rows[int(d['ids'][j])]['mint'],day=rows[int(d['ids'][j])]['day'],age_seconds=float(d['age'][j]),score=float(p[j]),success=int(d['barrier'][j])) for j in top])
        results.append(record)
        ax.hist(counts,bins=np.arange(counts.min()-.5,counts.max()+1.5),color='#b67ac9',alpha=.85,label='1,000 random selections')
        ax.axvline(success,color='#e83e8c',lw=3,label=f'Zeta: {success}/100')
        ax.set(title=' / '.join(day[5:] for day in days),xlabel='Successful picks out of 100',ylabel='Random runs')
        ax.legend(fontsize=8)
    fig.suptitle('Frozen Zeta versus random picks — >5-minute spacing per coin')
    fig.tight_layout();fig.savefig(OUT/'random_comparison.png',dpi=160);plt.close(fig)
    (OUT/'results.json').write_text(json.dumps(results,indent=2))
    lines=['# Zeta: top 100 versus random','',protocol['limitations'],'',
        'Target: +20% before -10% within five minutes. Same frozen model, active rows only, no fitting or threshold tuning.',
        'Each method selects 100 moments, strictly more than five minutes apart within each coin. Random selection repeated 1,000 times. Raw selected-pick counts; not the earlier equal-coin-weighted precision.', '',
        '| Dates | Eligible coins | Zeta successes /100 | Random mean /100 | Random central 95% range | Random runs matching/beating Zeta |',
        '|---|---:|---:|---:|---:|---:|']
    for r in results:
        lines.append(f"| {' to '.join(r['days'])} | {r['eligible_coins']} | {r['model_successes']} | {r['random_mean']:.1f} | {r['random_central95']} | {r['random_runs_at_least_model']}/1000 |")
    lines+=['','Model coin selection is allowed to differ from random: this tests total ranking value, not whether timing adds value beyond coin/age selection.',
        'Saved predictions reproduced from frozen model and cached features to 1e-12; source hashes and per-pick outcomes recorded. Reserved labels untouched.', '', '![Comparison](random_comparison.png)']
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps([{k:v for k,v in r.items() if k not in ('model_picks','random_success_counts')} for r in results],indent=2))

if __name__=='__main__':main()
