"""One predeclared class-weighting comparison; unchanged five-minute task."""
import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import time
import numpy as np
import torch
from .quiet import Forecast, prior, prepare, evaluate, SCHEMA, FEATURES
from .run_quiet import fit, write
from .local_cohort import sources
from .run_trial import daily_rate
from .probability_audit import summary as probability_summary


def multipliers(frequencies):
    if frequencies.shape != (5,) or not torch.isfinite(frequencies).all() or (frequencies <= 0).any():
        raise ValueError('Need five positive training frequencies')
    return (.2 / frequencies).sqrt().clamp(.5, 2.)


def reweight(coin, factors):
    """Preserve equal coin mass and original active/quiet mass, change classes only."""
    w = torch.zeros_like(coin.w)
    for k in (0, 1):
        mask = (coin.y != -100) & (coin.kinds == k)
        if not mask.any():
            continue
        scaled = coin.w[mask].double() * factors[coin.y[mask]].double()
        w[mask] = (scaled / scaled.sum() * coin.w[mask].double().sum()).float()
    if not torch.isfinite(w).all() or not torch.isclose(w.sum(), coin.w.sum()):
        raise ValueError('Invalid class-weighted coin')
    return replace(coin, w=w)


def classification(report):
    output = {}
    for group in ('active', 'quiet'):
        matrix = np.zeros((5, 5)); raw = np.zeros((5, 5), dtype=np.int64); coins = 0
        for row in report['per_coin'].values():
            c = np.array(row[group]['confusion'])
            if c.sum():
                matrix += c / c.sum(); raw += c; coins += 1
        matrix /= coins
        actual, predicted = matrix.sum(1), matrix.sum(0)
        precision = np.divide(matrix.diagonal(), predicted, out=np.zeros(5), where=predicted>0)
        recall = np.divide(matrix.diagonal(), actual, out=np.zeros(5), where=actual>0)
        f1 = np.divide(2*precision*recall, precision+recall, out=np.zeros(5), where=(precision+recall)>0)
        output[group] = dict(precision=precision.tolist(), recall=recall.tolist(), f1=f1.tolist(),
            macro_f1=float(f1.mean()), balanced_accuracy=float(recall.mean()),
            confusion_equal_coin=matrix.tolist(), confusion_raw=raw.tolist(),
            actual_share=actual.tolist(), predicted_share=predicted.tolist(),
            undefined_precision_policy='report zero when no predictions')
    return output


@torch.no_grad()
def probabilities(model, coins):
    data = {k:dict(y=[], p=[], ids=[]) for k in (0, 1)}
    model.eval()
    for i, coin in enumerate(coins):
        hidden = None; outputs = []
        for x, _, _, _ in coin.batches():
            z, hidden = model(x, hidden); outputs.append(z.softmax(-1)[:, 4])
        p = torch.cat(outputs).numpy()
        for k in (0, 1):
            mask = ((coin.y != -100) & (coin.kinds == k)).numpy()
            data[k]['y'].append((coin.y.numpy()[mask] == 4).astype(float))
            data[k]['p'].append(p[mask]); data[k]['ids'].append(np.full(mask.sum(), i))
    result = {}
    for k, name in ((0, 'active'), (1, 'quiet')):
        a = {key:np.concatenate(v) for key, v in data[k].items()}
        r = probability_summary(a['y'], a['p'], a['ids'])
        # Do not create a new test-derived selection cutoff.
        r.pop('high_score_group'); result[name] = r
    return result


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(8*1024**2), b''): h.update(b)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true'); args = parser.parse_args()
    if not args.execute: parser.error('--execute required')
    root = Path(__file__).resolve().parents[3]
    old = root/'alpha/generated/quiet_20260929_v1'
    local = root/'alpha/generated/emerald_cohort_200_local'
    out = root/'alpha/generated/class_weighted_20260930_v1'; out.mkdir(exist_ok=False)
    status = dict(status='running', pid=os.getpid(), started=time.time())
    def progress(**kw): status.update(kw); write(out/'status.json', status)
    try:
        torch.set_num_threads(1)
        original = json.loads((old/'manifest.json').read_text())
        inspections = json.loads((old/'inspection.json').read_text())
        cohort = json.loads((local/'manifest.json').read_text())
        for name in ('quiet.py','run_quiet.py','features.py','model.py','contract.py','archive.py','local_cohort.py','run_trial.py'):
            if sha(Path(__file__).with_name(name)) != original['code_sha256'][name]:
                raise ValueError(f'Baseline implementation changed: {name}')
        if sha(local/'manifest.json') != original['source_manifest_sha256']:
            raise ValueError('Cohort changed')
        baseline_hash = sha(old/'gru/best.pt')
        protocol = dict(base_manifest=original, baseline_checkpoint_sha256=baseline_hash,
            comparison='Saved ordinary-loss GRU versus fresh same-seed class-weighted GRU',
            factors='clip(sqrt(0.2 / training coin-balanced 80/20 class frequency), 0.5, 2)',
            normalization='Renormalize separately within each coin and active/quiet group to original group mass',
            selection='Unchanged natural-frequency validation 80/20 cross-entropy, patience 5, min_delta .001',
            test_use='Exploratory reused test only after checkpoint selection; no tuning or target changes',
            code_sha256=sha(Path(__file__)))
        write(out/'protocol.json', protocol)
        splits = {}; audits = {}; tensor_bytes = 0
        for split in ('train', 'validation', 'test'):
            coins = []; day = cohort['splits'][split]['day']; fx, _ = daily_rate(local/f'fx_{day}.json', day)
            for i, (source, row) in enumerate(sources(local, split), 1):
                progress(stage='preparing', split=split, coin=i)
                if sha(local/row['file']) != row['sha256']: raise ValueError('Raw file changed')
                c = prepare(source.transactions, source.coin['mint'], source.graduation, source.coverage_end, fx, row['inspection'])
                expected = dict(inspections[c.mint]); expected.pop('split')
                if c.audit != expected: raise ValueError('Prepared input audit changed')
                tensor_bytes += sum(t.numel()*t.element_size() for t in (c.x,c.y,c.kinds,c.w))
                if tensor_bytes > 2*1024**3: raise MemoryError('Tensor RAM limit')
                coins.append(c); audits[c.mint] = dict(split=split, **c.audit)
                print(f'Prepared {split} {i}', flush=True)
            splits[split] = coins
        all_coins = [c for cs in splits.values() for c in cs]
        if len({c.mint for c in all_coins}) != len(all_coins): raise ValueError('Duplicate coin')
        for a,b in (('train','validation'),('validation','test')):
            if max(c.end for c in splits[a]) > min(c.start for c in splits[b]): raise ValueError('Coverage overlap')
        freq = prior(splits['train']); factors = multipliers(freq)
        torch.testing.assert_close(freq, torch.tensor(original['training_prior'], dtype=torch.float64))
        weighted_train = [reweight(c, factors) for c in splits['train']]
        protocol.update(training_prior=freq.tolist(), class_multipliers=factors.tolist(),
                        resulting_training_mass=prior(weighted_train).tolist(), tensor_bytes=tensor_bytes)
        write(out/'protocol.json', protocol); write(out/'inspection.json', audits)
        print('Class factors:', factors.tolist(), flush=True)
        # The exact original fitter controls initialization, shuffling, optimizer, stopping and selection.
        model = fit('gru', dict(splits, train=weighted_train), out/'weighted_gru', progress)
        progress(stage='frozen_evaluation')
        saved = torch.load(old/'gru/best.pt', map_location='cpu', weights_only=True)
        if saved['schema'] != SCHEMA or tuple(saved['features']) != FEATURES: raise ValueError('Checkpoint contract')
        baseline = Forecast('gru'); baseline.load_state_dict(saved['weights'])
        results = {}; diagnostics = {}; prob = {}
        for split in ('validation','test'):
            results[split] = {}; diagnostics[split] = {}; prob[split] = {}
            for name, m in (('ordinary', baseline), ('weighted', model)):
                r = evaluate(m, splits[split]); results[split][name] = r
                diagnostics[split][name] = classification(r)
                prob[split][name] = probabilities(m, splits[split])
            write(out/'results.json', results); write(out/'classification.json', diagnostics); write(out/'probabilities.json', prob)
        old_test = json.loads((old/'test_report.json').read_text())['gru']
        if results['test']['ordinary'] != old_test: raise ValueError('Baseline replay mismatch')
        if sha(old/'gru/best.pt') != baseline_hash: raise ValueError('Baseline checkpoint changed')
        progress(status='complete', stage='complete', finished=time.time(), baseline_replay_exact=True)
        print('Complete; baseline replay exact, old weights unchanged.', flush=True)
    except BaseException as exc:
        progress(status='failed', error=f'{type(exc).__name__}: {exc}'); raise


if __name__ == '__main__': main()
