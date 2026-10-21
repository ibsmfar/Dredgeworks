"""Audit saved candidate outcomes without refitting or claiming portfolio PnL."""
from datetime import datetime, timezone
import numpy as np
from .pipeline import OUT, read, sha, write


def audit():
    results = []
    for variant in (1, 2):
        folder = OUT / f'zeta_2_{variant}'
        for prefix in ('', 'net_'):
            report = read(folder / ('NET_TRAINED.json' if prefix else 'TRAINED.json'))
            model = folder / ('net_model.txt' if prefix else 'model.txt')
            if sha(model) != report['model_sha256']:
                raise ValueError('Saved model digest mismatch')
            for scenario, recorded in report['reused_evaluation'].items():
                recorded = recorded['outcomes'] if prefix else recorded
                with np.load(folder / f'{prefix}evaluation_{scenario}.npz') as d:
                    selected = (d['k'] == 0) & (d['score' if prefix else 'p'] >= report['policy']['cutoff'])
                    closed = selected & (d['status'] == 0)
                    failed = selected & (d['status'] == 1)
                    known = closed | failed
                    net = d['net'][known]
                    if not np.all(np.isfinite(net)):
                        raise ValueError('Nonfinite known outcome')
                    total = float(net.sum())
                    if not np.isclose(total, recorded['independent_ticket_net_usd'], atol=1e-8):
                        raise ValueError('Saved outcome sum differs from report')
                    ids = d['ids'][known]
                    by_coin = np.bincount(ids, weights=net)
                    best = int(by_coin.argmax())
                    ordered = np.sort(net)
                    top_n = max(1, int(np.ceil(len(net) * .01)))
                    results.append(dict(
                        variant=variant, model='net_regression' if prefix else 'barrier_classifier',
                        scenario=scenario, closed=int(closed.sum()), failed_buys=int(failed.sum()),
                        closed_payoff_sum=float(d['net'][closed].sum()),
                        failed_buy_cost_sum=float(d['net'][failed].sum()),
                        independent_candidate_payoff_sum=total,
                        mean_including_failed_buys=float(net.mean()) if len(net) else None,
                        quantiles=np.quantile(net, [0, .01, .5, .99, 1]).tolist() if len(net) else [],
                        top_one_percent_payoff_sum=float(ordered[-top_n:].sum()),
                        payoff_sum_excluding_top_one_percent=float(ordered[:-top_n].sum()),
                        best_coin_index=best, best_coin_payoff_sum=float(by_coin[best]),
                        payoff_sum_excluding_best_coin=total-float(by_coin[best]),
                        model_hash_verified=True, report_sum_verified=True))
    now = datetime.now(timezone.utc)
    path = OUT / f"candidate_audit_{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    write(path, dict(at=now.isoformat(), results=results,
        interpretation='Overlapping independent $1 candidate payoffs; NOT shared $100 portfolio PnL. Tail exclusions are descriptive sensitivity checks, not changed training targets or selection rules.',
        target_choice='Open; all four fits are experimental comparisons',
        validation_complete=False))
    print(path)
    for r in results:
        if r['scenario'] == 'observed_mean_proxy':
            print({k:r[k] for k in ('variant','model','closed','failed_buys',
                'independent_candidate_payoff_sum','failed_buy_cost_sum',
                'payoff_sum_excluding_top_one_percent','payoff_sum_excluding_best_coin')})


if __name__ == '__main__':
    audit()
