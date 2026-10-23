#!/usr/bin/env python3
"""Compare extracted helpers with their pre-migration Git source, offline.

Run from repository root with .venv-ml/bin/python. No project CLI, provider,
archive or training entry point is executed. Baseline revision is pinned in
migration.json; the script evaluates only selected pure function definitions.
"""
import ast
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import warnings

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score
from core.decoding import pumpswap
from core.ml import window_features, barrier_labels, barrier_metrics
from core.util import base58

BASE = json.loads((Path(__file__).with_name('migration.json')).read_text())['baseline_commit']
checks = 0


def original(path, names, **scope):
    text = subprocess.check_output(['git', 'show', f'{BASE}:{path}'], cwd=ROOT, text=True)
    nodes = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names), (path, names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, 'exec'), scope)
    return scope


def outcome(fn, *args, **kwargs):
    try:
        return ('ok', fn(*args, **kwargs))
    except Exception as exc:
        return ('error', type(exc).__name__, str(exc))


def equal(a, b):
    global checks
    if isinstance(a, tuple):
        assert a[0] == b[0], (a, b)
        if a[0] == 'error':
            assert a == b, (a, b)
        else:
            equal(a[1], b[1])
    elif isinstance(a, np.ndarray):
        np.testing.assert_array_equal(a, b)
    elif isinstance(a, dict):
        assert a.keys() == b.keys()
        for k in a:
            equal(a[k], b[k])
    elif isinstance(a, (list, tuple)):
        assert len(a) == len(b)
        for x, y in zip(a, b):
            equal(x, y)
    else:
        assert a == b or (isinstance(a, float) and np.isnan(a) and np.isnan(b)), (a, b)
    checks += 1


rng = np.random.default_rng(308)
codec = original('ml_pipeline/probe_pump_migrations_helius.py', {'b58encode', 'b58decode'}, BASE58_ALPHABET=base58.BASE58_ALPHABET)
for n in range(130):
    raw = bytes(n % 5) + rng.bytes(n)
    equal(codec['b58encode'](raw), base58.b58encode(raw))
    equal(codec['b58decode'](base58.b58encode(raw)), raw)
for invalid in ('0', ' O', 'I', 'l', '\n'):
    equal(outcome(codec['b58decode'], invalid), outcome(base58.b58decode, invalid))

for path, layouts in [('rl_trader/pumpswap_events.py', pumpswap.SEPTEMBER_2026_LAYOUTS), ('zeta/execution/pump_events.py', pumpswap.OCTOBER_2026_LAYOUTS)]:
    import types
    scope = dict(LAYOUTS=layouts, DISCRIMINATORS=pumpswap.DISCRIMINATORS, PROGRAM=pumpswap.PROGRAM,
                 EVENT_CPI_PREFIX=pumpswap.EVENT_CPI_PREFIX, b58encode=codec['b58encode'],
                 b58decode=codec['b58decode'], base64=base64)
    # Get independent baseline layouts too: pure assignments only, no imports.
    text = subprocess.check_output(['git', 'show', f'{BASE}:{path}'], cwd=ROOT, text=True)
    tree = ast.parse(text)
    statements = [n for n in tree.body if isinstance(n, (ast.Assign, ast.FunctionDef))]
    scope['hashlib'] = hashlib
    exec(compile(ast.Module(body=statements, type_ignores=[]), path, 'exec'), scope)
    equal(scope['LAYOUTS'], layouts)
    decode = lambda raw: pumpswap.decode_event(raw, layouts=layouts)
    transaction = lambda tx: pumpswap.transaction_events(tx, decoder=decode)
    for name, fields in layouts.items():
        payload = hashlib.sha256(('event:' + name).encode()).digest()[:8]
        payloads = [payload]
        for field, kind in fields:
            payload += (b'\x03\0\0\0buy' if kind == 'string' else
                        (bytes([1]) if kind == 'bool' else bytes({'u8': 1, 'u16': 2, 'u64': 8, 'i64': 8, 'i128': 16, 'pubkey': 32}[kind])))
            payloads.extend([payload, payload[:-1], payload + b'\xff'])
        for raw in payloads:
            equal(outcome(scope['decode_event'], raw), outcome(decode, raw))
            tx = {'meta': {'innerInstructions': [{'instructions': [{'programId': pumpswap.PROGRAM, 'data': base58.b58encode(pumpswap.EVENT_CPI_PREFIX + raw)}]}]}}
            equal(outcome(scope['transaction_events'], tx), outcome(transaction, tx))
    for tx in json.loads((ROOT / 'zeta/execution/tests/fixtures/deployed_swap_receipts.json').read_text()):
        equal(outcome(scope['transaction_events'], tx), outcome(transaction, tx))

extra = original('alpha/lightgbm/fixed_trial.py', {'extras'}, np=np)['extras']
context = original('alpha/lightgbm/multiday_data.py', {'context'}, np=np)['context']
label = original('alpha/barrier_lightgbm/labels.py', {'first_touch'}, np=np, math=__import__('math'))['first_touch']
metric = original('alpha/barrier_lightgbm/small_trial.py', {'weights', 'decision', 'scores', 'thresholds', 'bootstrap'}, np=np,
                  average_precision_score=average_precision_score, roc_auc_score=roc_auc_score, FLOORS=(.4, .5, .6, .7))
with warnings.catch_warnings():
    warnings.simplefilter('ignore', RuntimeWarning)
    for n in (1, 10, 75, 400):
        t = np.cumsum(rng.integers(0, 15, n)); x = rng.random((n, 11)).astype(np.float32)
        ends = rng.random(n) > .25; ends[0] = True
        size = rng.random(n) * 20; begin = np.arange(n)
        equal(extra(x, t, ends), window_features.extras(x, t, ends))
        equal(context(x, t, ends, size, begin), window_features.context(x, t, ends, size, begin))
        a = label(t, x[:, 7], int(t[-1] + 601), lower=.1)
        b = barrier_labels.first_touch(t, x[:, 7], int(t[-1] + 601), lower=.1)
        for aa, bb in zip(a, b): equal(aa, bb)
    ids = np.repeat(np.arange(40), 8)
    kinds = np.tile([0, 0, 0, 0, 0, 0, 1, 1], 40)
    p = rng.random(len(ids)); y = rng.integers(0, 2, len(ids)); rows = [{'day': str(i % 2)} for i in range(40)]
    for truth in (y, np.zeros(len(y), int), np.ones(len(y), int)):
        d = {'ids': ids, 'k': kinds, 'outcome': rng.integers(-1, 2, len(ids)), 'barrier': truth}
        for kind in (None, 0, 1): equal(metric['weights'](d, kind), barrier_metrics.weights(d, kind))
        for kind in (0, 1, 2):
            equal(metric['decision'](d, truth, p, .5, kind), barrier_metrics.decision(d, truth, p, .5, kind))
            equal(metric['scores'](d, truth, p, kind), barrier_metrics.scores(d, truth, p, kind))
        equal(metric['thresholds'](d, p, rows, 'barrier'), barrier_metrics.thresholds(d, p, rows, 'barrier'))
        equal(metric['bootstrap'](d, truth, p, .5), barrier_metrics.bootstrap(d, truth, p, .5))
print(json.dumps({'status': 'passed', 'comparisons': checks, 'baseline_commit': BASE}))
