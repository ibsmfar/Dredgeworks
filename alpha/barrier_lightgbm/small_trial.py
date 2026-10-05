"""Local-cache-only, fixed-parameter endpoint versus +20%/-10% pilot.

No archive imports, no reserved labels, no mutation of earlier outputs.
Run from repository root: .venv-ml/bin/python -m alpha.barrier_lightgbm.small_trial
"""
import os
for _name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[_name] = '2'

import fcntl
import hashlib
import json
import math
from pathlib import Path
import time
import traceback

import lightgbm as lgb
import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score, precision_recall_curve

from .labels import first_touch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'alpha/generated/multiday_lightgbm_20261001_v1'
OUT = ROOT / 'alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1'
FEATURES = ['buy_direction', 'swap_usd_log1p', 'price_change_log',
            'elapsed_seconds_log1p', 'quote_reserve_usd_log1p', 'coin_age',
            'cumulative_usd_log1p', 'return_since_start_log', 'drawdown',
            'is_trade', 'price_age_log1p', 'return_30s_log', 'return_120s_log',
            'return_300s_log', 'volume_30s_log1p', 'buy_share_30s',
            'volume_120s_log1p', 'buy_share_120s', 'transaction_count_30s_log1p',
            'transaction_count_120s_log1p', 'volatility_120s',
            'size_vs_prior_mean120', 'volume_rate_vs_prior120',
            'transaction_rate_vs_prior120', 'no_prior_activity120']
PARAMS = dict(objective='binary', metric='None', learning_rate=.04,
              num_leaves=15, max_depth=5, min_data_in_leaf=200,
              bagging_fraction=.8, bagging_freq=1, feature_fraction=.8,
              lambda_l1=1., lambda_l2=5., seed=7, num_threads=2,
              deterministic=True, force_col_wise=True, verbosity=-1)
TARGETS = ('endpoint', 'barrier')
FLOORS = (.4, .5, .6, .7)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def write(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    tmp.replace(path)


def status(stage, **kwargs):
    write(OUT / 'status.json', dict(stage=stage, pid=os.getpid(),
                                  updated=time.time(), **kwargs))
    print(stage, json.dumps(kwargs), flush=True)


def freeze():
    cohort = json.loads((SOURCE / 'cohort.json').read_text())
    development = [cohort['train'][day][i] for i in range(25)
                   for day in sorted(cohort['train'])]
    splits = {
        'train': [r for r in development if r['day'] <= '2026-08-17'],
        'round_selection': [r for r in development if '2026-08-19' <= r['day'] <= '2026-08-20'],
        'threshold_selection': [r for r in development if '2026-08-22' <= r['day'] <= '2026-08-23'],
        'later_validation': [cohort['validation'][day][i] for i in range(13)
                             for day in sorted(cohort['validation'])][:50],
    }
    assert [len(r) for r in splits.values()] == [200, 50, 50, 50]
    assert len({r['mint'] for rows in splits.values() for r in rows}) == 350
    previous_end = None
    for rows in splits.values():
        if previous_end is not None:
            assert previous_end < min(r['start'] for r in rows)
        previous_end = max(r['end'] for r in rows)
        for r in rows:
            assert Path(r['path']).resolve().parent == (SOURCE / 'coins').resolve()
            assert Path(r['path']).is_file()
    protocol = dict(
        version='p20-m10-small-v1', upper=.20, lower=.10, horizon_seconds=300,
        targets={'endpoint': 'cached five-minute endpoint >=20%',
                 'barrier': '+20% first before -10%; expiry or downside first = 0'},
        source_cohort_sha256=sha(SOURCE / 'cohort.json'), splits=splits,
        features=FEATURES, parameters=PARAMS, max_rounds=300,
        training_sampling='Uniform up to 1000 active origins per coin; all eligible quiet origins',
        weighting='Equal coin mass; 80/20 active/quiet within coin when both exist',
        round_selection='Minimum active equal-coin binary log loss on Aug 19-20 only',
        thresholds='For each model and outcome: max recall at precision floor .4/.5/.6/.7, >=20 called coins and both Aug 22-23 days',
        comparison='Both scores evaluated against both outcomes; common barrier threshold policy is the matched comparison',
        validation='50 outcome-blind later coins from already-exposed development data; no fresh test claim',
        coverage='Origins before coverage end minus 600 seconds; labels use ordered cached execution marks',
        limitations=['Float32 relative price marks; no new raw/economic-price verification',
                     'Last ten minutes excluded; no full raw-tail reconstruction',
                     'Overlapping origins are dependent; no executable PnL claim',
                     'Sparse 2-day selection and 4-day validation; exploratory pilot'],
        reserved_labels_loaded=False, archive_access=False, hyperparameter_search=False,
        code_sha256={str(p.relative_to(ROOT)): sha(p) for p in
                     (Path(__file__), Path(__file__).with_name('labels.py'))})
    path = OUT / 'protocol.json'
    if path.exists():
        assert json.loads(path.read_text()) == protocol, 'Frozen protocol changed'
    else:
        write(path, protocol)
    return protocol


def brute(age, price, i, duration):
    if age[i] >= duration - 600:
        return -100, -1
    up, down = price[i] + math.log1p(.2), price[i] + math.log1p(-.1)
    for j in range(i + 1, len(age)):
        if age[j] > age[i] + 300:
            break
        if price[j] >= up:
            return 1, j
        if price[j] <= down:
            return -1, j
    return 0, -1


def verify_labeler():
    rng = np.random.default_rng(721)
    checked = 0
    for _ in range(80):
        n = int(rng.integers(5, 90))
        age = np.cumsum(rng.integers(0, 110, n))
        p = np.cumsum(rng.normal(0, .10, n))
        duration = int(age[-1] + rng.integers(1, 1000))
        y, t = first_touch(age, p, duration, upper=.20, lower=.10)
        for i in range(n):
            assert (int(y[i]), int(t[i])) == brute(age, p, i, duration)
            checked += 1
    # First touch wins even with equal timestamps; exactly 300s is in the horizon.
    examples = [([0, 0, 0], [1, .89, 1.25], -1),
                ([0, 0, 0], [1, 1.25, .89], 1),
                ([0, 300, 301], [1, 1.25, .89], 1),
                ([0, 301], [1, 1.25], 0)]
    for a, p, expected in examples:
        y, _ = first_touch(np.array(a), np.log(p), 2000, upper=.20, lower=.10)
        assert y[0] == expected
    for level, expected in [(math.log1p(.2), 1), (math.log1p(-.1), -1)]:
        y, _ = first_touch(np.array([0, 1]), np.array([0., level]), 2000, upper=.20, lower=.10)
        assert y[0] == expected
    return dict(synthetic_origins_checked=checked, edge_cases=len(examples)+2)


def prepare(name, rows):
    path = OUT / f'{name}.npz'
    meta = OUT / f'{name}_data.json'
    if path.exists() and meta.exists():
        record = json.loads(meta.read_text())
        assert sha(path) == record['sha256']
        return dict(np.load(path)), record
    parts = {key: [] for key in ('x', 'endpoint', 'barrier', 'outcome', 'k', 'ids', 'age', 'touch_delay')}
    records = []
    for i, row in enumerate(rows):
        assert sha(row['path']) == row['sha256'], 'Source cache changed'
        with np.load(row['path']) as z:
            age = z['age']; price = z['x'][:, 7]; kind = z['k']
            assert z['x'].shape[1] == 26 and np.all(np.isin(kind, [0, 1]))
            y, touch = first_touch(age, price, row['end'] - row['start'], upper=.20, lower=.10)
            for j in np.linspace(0, len(age) - 1, min(10, len(age)), dtype=int):
                assert (int(y[j]), int(touch[j])) == brute(age, price, j, row['end'] - row['start'])
            good = y != -100
            active = np.flatnonzero(good & (kind == 0))
            quiet = np.flatnonzero(good & (kind == 1))
            available = len(active)
            if name == 'train' and len(active) > 1000:
                active = active[np.linspace(0, len(active) - 1, 1000, dtype=int)]
            take = np.sort(np.r_[active, quiet])
            assert len(take), 'Coin would silently disappear'
            values = dict(x=z['x'][take, :25], endpoint=(z['y'][take] == 4).astype(np.int8),
                          barrier=(y[take] == 1).astype(np.int8), outcome=y[take],
                          k=kind[take], ids=np.full(len(take), i, np.int32), age=age[take],
                          touch_delay=np.where(touch[take] >= 0,
                                               age[np.maximum(touch[take], 0)] - age[take], -1))
            for key, value in values.items():
                parts[key].append(value)
            records.append(dict(mint=row['mint'], day=row['day'], source_sha256=row['sha256'],
                                source_rows=len(age), excluded_coverage_rows=int((~good).sum()),
                                eligible_active=available, retained_active=len(active), quiet=len(quiet)))
        if (i + 1) % 25 == 0:
            status('preparing', split=name, coins=i + 1, total=len(rows))
    d = {key: np.concatenate(value) for key, value in parts.items()}
    assert np.isfinite(d['x'][:, :21]).all() and not np.isinf(d['x']).any()
    np.savez_compressed(path, **d)
    record = dict(coins=records, rows=len(d['ids']), sha256=sha(path),
                  real_oracle_checks=sum(min(10, r['source_rows']) for r in records))
    write(meta, record)
    return d, record


def weights(d, kind=None):
    ids = d['ids']; n = int(ids.max()) + 1
    counts = [np.bincount(ids[d['k'] == k], minlength=n) for k in (0, 1)]
    both = (counts[0] > 0) & (counts[1] > 0)
    w = np.zeros(len(ids))
    for k in (0, 1):
        if kind is not None and k != kind:
            continue
        m = d['k'] == k
        mass = np.where(both[ids[m]], .8 if k == 0 else .2, 1.) if kind is None else 1.
        w[m] = mass / counts[k][ids[m]]
    return w


def decision(d, y, p, cutoff, kind=0):
    m = d['k'] == kind
    if not m.any():
        return None
    truth = y[m]; prediction = p[m] >= cutoff; w = weights(d, kind)[m]; w /= w.sum()
    cm = np.bincount(2 * truth + prediction, weights=w, minlength=4).reshape(2, 2)
    raw = np.bincount(2 * truth + prediction, minlength=4).reshape(2, 2)
    tp = cm.diagonal(); actual = cm.sum(1); predicted = cm.sum(0)
    precision = np.divide(tp, predicted, out=np.zeros(2), where=predicted > 0)
    recall = np.divide(tp, actual, out=np.zeros(2), where=actual > 0)
    f1 = np.divide(2 * precision * recall, precision + recall,
                   out=np.zeros(2), where=(precision + recall) > 0)
    called = m & (p >= cutoff)
    mass = weights(d, kind)
    denominator = mass[called].sum()
    outcomes = {name: float(mass[called & (d['outcome'] == value)].sum() / denominator)
                if denominator else None for value, name in [(-1, 'downside_first'), (0, 'expiry'), (1, 'upside_first')]}
    return dict(cutoff=float(cutoff), accuracy=float(tp.sum()), precision=precision.tolist(),
                recall=recall.tolist(), f1=f1.tolist(), macro_f1=float(f1.mean()),
                balanced_accuracy=float(recall.mean()), confusion_equal_coin=cm.tolist(),
                confusion_counts=raw.tolist(), raw_support=raw.sum(1).tolist(),
                prevalence=float(actual[1]), coverage=float(predicted[1]),
                called_rows=int(called.sum()), called_coins=int(len(np.unique(d['ids'][called]))),
                called_outcomes=outcomes)


def scores(d, y, p, kind=0):
    m = d['k'] == kind
    if not m.any():
        return None
    q = np.clip(p[m], 1e-15, 1 - 1e-15); yy = y[m]
    w = weights(d, kind)[m]; w /= w.sum()
    result = decision(d, y, p, .5, kind)
    result.update(log_loss=float(np.dot(w, -yy * np.log(q) - (1 - yy) * np.log1p(-q))),
                  brier=float(np.dot(w, (q - yy) ** 2)),
                  average_precision=float(average_precision_score(yy, q, sample_weight=w)) if yy.any() else None,
                  auc=float(roc_auc_score(yy, q, sample_weight=w)) if len(np.unique(yy)) == 2 else None,
                  mean_probability=float(np.dot(w, q)))
    result['probability_quantiles_raw_by_truth'] = {
        str(c): np.quantile(q[yy == c], [0, .1, .25, .5, .75, .9, 1]).tolist()
        if (yy == c).any() else None for c in (0, 1)}
    bins = np.minimum((q * 10).astype(int), 9)
    result['reliability'] = [dict(bin=b, mass=float(w[bins == b].sum()),
                                predicted=float(np.average(q[bins == b], weights=w[bins == b])),
                                observed=float(np.average(yy[bins == b], weights=w[bins == b])))
                             for b in range(10) if (bins == b).any()]
    return result


def thresholds(d, p, rows, target):
    m = d['k'] == 0; yy = d[target][m]; q = p[m]
    w = weights(d, 0)[m]; ids = d['ids'][m]
    order = np.argsort(-q, kind='stable')
    q = q[order]; yy = yy[order]; w = w[order]; ids = ids[order]
    ends = np.flatnonzero(np.r_[q[:-1] != q[1:], True])
    tp = np.cumsum(w * yy)[ends]; mass = np.cumsum(w)[ends]
    precision = tp / mass; recall = tp / np.sum(w * yy)
    coin_first = np.zeros(len(ids), int)
    coin_first[np.unique(ids, return_index=True)[1]] = 1
    coins = np.cumsum(coin_first)[ends]
    day_ids = np.array([rows[i]['day'] for i in ids])
    day_first = np.zeros(len(ids), int)
    day_first[np.unique(day_ids, return_index=True)[1]] = 1
    days = np.cumsum(day_first)[ends]
    result = {}
    for floor in FLOORS:
        eligible = np.flatnonzero((precision >= floor) & (coins >= 20) & (days == 2))
        if not len(eligible):
            result[str(floor)] = dict(attainable=False)
            continue
        # Descending score order: first maximum recall breaks ties toward a higher cutoff.
        j = eligible[np.argmax(recall[eligible])]
        cutoff = float(q[ends[j]])
        result[str(floor)] = dict(attainable=True, cutoff=cutoff,
                                  development=decision(d, d[target], p, cutoff),
                                  called_days=int(days[j]))
    return result


def fit(target, train, selection):
    model_path = OUT / f'{target}_model.txt'
    record_path = OUT / f'{target}_fit.json'
    if model_path.exists() and record_path.exists():
        record = json.loads(record_path.read_text())
        assert sha(model_path) == record['model_sha256']
        return lgb.Booster(model_file=str(model_path)), record
    sw = weights(train); sw *= len(sw) / sw.sum()
    ds_train = lgb.Dataset(train['x'], label=train[target], weight=sw, feature_name=FEATURES)
    ds_selection = lgb.Dataset(selection['x'], label=selection[target], reference=ds_train)
    active = [weights(train, 0), weights(selection, 0)]
    def metric(p, dataset):
        y = dataset.get_label(); q = np.clip(p, 1e-15, 1 - 1e-15)
        w = active[0 if dataset is ds_train else 1]
        return 'active_log_loss', float(np.dot(w, -y * np.log(q) - (1-y) * np.log1p(-q)) / w.sum()), False
    def pulse(env):
        if (env.iteration + 1) % 50 == 0:
            status('fitting', target=target, round=env.iteration + 1)
    history = {}; start = time.monotonic()
    status('fitting', target=target, round=0)
    model = lgb.train(PARAMS, ds_train, num_boost_round=300,
                      valid_sets=[ds_train, ds_selection], valid_names=['train', 'round_selection'],
                      feval=metric, callbacks=[lgb.record_evaluation(history), pulse])
    best = int(np.argmin(history['round_selection']['active_log_loss']) + 1)
    model.save_model(str(OUT / f'{target}_all_rounds.txt'))
    model.save_model(str(model_path), num_iteration=best)
    reloaded = lgb.Booster(model_file=str(model_path))
    np.testing.assert_allclose(model.predict(selection['x'], num_iteration=best),
                               reloaded.predict(selection['x']), atol=1e-12)
    record = dict(target=target, selected_round=best, training_seconds=time.monotonic()-start,
                  history=history, model_sha256=sha(model_path), parameters=PARAMS,
                  feature_importance_gain=reloaded.feature_importance('gain').tolist())
    write(record_path, record)
    return reloaded, record


def bootstrap(d, y, p, cutoff):
    w = weights(d, 0); pred = p >= cutoff; n = int(d['ids'].max()) + 1
    terms = np.stack([np.bincount(d['ids'], weights=w * mask, minlength=n)
                      for mask in [(y == 1) & pred, (y == 0) & pred, (y == 1) & ~pred]], axis=1)
    rng = np.random.default_rng(707)
    counts = rng.multinomial(n, np.full(n, 1/n), size=500)
    totals = counts @ terms
    precision = np.divide(totals[:, 0], totals[:, 0]+totals[:, 1], out=np.full(500, np.nan), where=(totals[:, 0]+totals[:, 1])>0)
    recall = np.divide(totals[:, 0], totals[:, 0]+totals[:, 2], out=np.full(500, np.nan), where=(totals[:, 0]+totals[:, 2])>0)
    return dict(precision_95=np.nanquantile(precision, [.025, .975]).tolist() if np.isfinite(precision).any() else None,
                recall_95=np.nanquantile(recall, [.025, .975]).tolist() if np.isfinite(recall).any() else None,
                method='500 whole-coin bootstrap draws; does not capture uncertainty from new market days')


def evaluate(models, data, protocol, policies):
    result = {}
    for name, model in models.items():
        result[name] = {}
        train = data['train']; wt = weights(train, 0)
        prior = float(np.dot(wt, train[name]) / wt.sum())
        for split, d in data.items():
            p = model.predict(d['x'])
            assert np.isfinite(p).all() and np.all((p >= 0) & (p <= 1))
            np.savez_compressed(OUT / f'{name}_{split}_predictions.npz', p=p, **{k:d[k] for k in d if k != 'x'})
            own = {kind: scores(d, d[name], p, i) for i, kind in enumerate(('active','quiet'))}
            own['train_frequency_baseline_active'] = scores(d, d[name], np.full(len(p), prior))
            cross = {}
            for outcome in TARGETS:
                m = d['k'] == 0; w = weights(d, 0)[m]
                cross[outcome] = dict(
                    average_precision=float(average_precision_score(d[outcome][m], p[m], sample_weight=w)),
                    auc=float(roc_auc_score(d[outcome][m], p[m], sample_weight=w)),
                    at_point_five=decision(d, d[outcome], p, .5), policies={})
                for floor, policy in policies[name][outcome].items():
                    if policy['attainable']:
                        value = decision(d, d[outcome], p, policy['cutoff'])
                        if split == 'later_validation':
                            value['coin_bootstrap'] = bootstrap(d, d[outcome], p, policy['cutoff'])
                        cross[outcome]['policies'][floor] = value
            slices = {}
            if split == 'later_validation':
                groups = [(day, np.array([protocol['splits'][split][i]['day'] == day for i in d['ids']]))
                          for day in sorted({r['day'] for r in protocol['splits'][split]})]
                groups += [(label, (d['age'] >= a) & (d['age'] < b)) for label,a,b in
                           [('age_0_5m',0,300), ('age_5_15m',300,900), ('age_15_60m',900,3600), ('age_1_12h',3600,43201)]]
                for label, mask in groups:
                    if not mask.any():
                        continue
                    subset = {k:v[mask] for k,v in d.items()}
                    slices[label] = {'own_target': scores(subset, subset[name], p[mask])}
                    policy = policies[name]['barrier']['0.5']
                    if policy['attainable']:
                        slices[label]['barrier_at_frozen_50_policy'] = decision(subset, subset['barrier'], p[mask], policy['cutoff'])
            result[name][split] = dict(own_target=own, cross_target=cross, slices=slices)
    return result


def run():
    OUT.mkdir(exist_ok=True)
    with (OUT / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (OUT / 'COMPLETE.json').exists():
            print('Already complete; no duplicate fitting.', flush=True)
            return
        started = time.monotonic()
        try:
            protocol = freeze()
            checks = verify_labeler(); write(OUT / 'label_verification.json', checks)
            data = {}; records = {}
            # Later validation is prepared only after both models and threshold policies freeze.
            for split in ('train', 'round_selection', 'threshold_selection'):
                data[split], records[split] = prepare(split, protocol['splits'][split])
            fits = {}; models = {}
            for target in TARGETS:
                models[target], fits[target] = fit(target, data['train'], data['round_selection'])
            threshold_data = data['threshold_selection']
            policies = {name: {target: thresholds(threshold_data, model.predict(threshold_data['x']),
                                                 protocol['splits']['threshold_selection'], target)
                               for target in TARGETS} for name, model in models.items()}
            frozen = dict(frozen_at=time.time(), models={name:rec['model_sha256'] for name,rec in fits.items()},
                          policies=policies, later_validation_loaded=False)
            frozen_path = OUT / 'frozen_policies.json'
            if frozen_path.exists():
                old = json.loads(frozen_path.read_text())
                assert old['policies'] == policies and old['models'] == frozen['models']
            else:
                write(frozen_path, frozen)
            data['later_validation'], records['later_validation'] = prepare('later_validation', protocol['splits']['later_validation'])
            status('scoring')
            result = evaluate(models, data, protocol, policies)
            write(OUT / 'results.json', result)
            write(OUT / 'data_summary.json', records)
            # Verify original bytes are intact, including the held-test guard.
            for rows in protocol['splits'].values():
                for r in rows:
                    assert sha(r['path']) == r['sha256']
            assert (SOURCE / 'structural_review_hold.json').exists()
            from .small_report import report
            report(OUT)
            write(OUT / 'COMPLETE.json', dict(seconds=time.monotonic()-started,
                                             source_hashes_verified=350,
                                             real_oracle_checks=sum(r['real_oracle_checks'] for r in records.values()),
                                             reserved_labels_loaded=False, archive_access=False,
                                             lightgbm_version=lgb.__version__))
            status('complete', seconds=round(time.monotonic()-started, 1))
        except BaseException as exc:
            status('failed', error=f'{type(exc).__name__}: {exc}', traceback=traceback.format_exc())
            raise


if __name__ == '__main__':
    run()
