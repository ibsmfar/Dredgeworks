"""Freeze outcome-blind later-coin membership and prepare evaluation-only paths.

Never imports a trainer, evaluates a policy, or admits experience to replay.
Incomplete coverage is a review item, not permission to score only survivors.
"""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from backfill_daily import day_window
from .corpus_queue import atomic_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'data/rl_diagnostics/fresh_validation_v1'
DATES = ('2026-08-26', '2026-08-27')
SALT = 'fresh-validation-v1-fixed-before-policy-evaluation'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def select(rows, excluded, count=100):
    eligible = [dict(r) for r in rows if r['mint'] not in excluded]
    return sorted(eligible, key=lambda r: hashlib.sha256(
        (SALT + r['mint']).encode()).hexdigest())[:count]


def prepare():
    OUT.mkdir(parents=True, exist_ok=False)
    excluded, indices = set(), []
    # Read identity columns only; never load prior test trajectories or returns.
    for path in sorted((ROOT / 'data').glob('rl*/**/index.sqlite')):
        if OUT in path.parents:
            continue
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'trajectories' not in tables:
                continue
            mints = {r[0] for r in conn.execute('SELECT DISTINCT mint FROM trajectories')}
            excluded.update(mints)
            indices.append(dict(path=str(path), mints=sorted(mints)))
    atomic_json(OUT / 'excluded_identities.json', dict(indices=indices, mints=sorted(excluded)))
    selected = []
    populations = {}
    with sqlite3.connect(f'file:{ROOT}/data/ml_universe/universe.sqlite?mode=ro', uri=True) as conn:
        conn.row_factory = sqlite3.Row
        for day in DATES:
            bounds = day_window(date.fromisoformat(day), 'America/Toronto')
            rows = conn.execute('SELECT mint,pool,migrated_epoch FROM graduated_mints '
                'WHERE migrated_epoch>=? AND migrated_epoch<? ORDER BY migrated_epoch,mint',
                (bounds.start_epoch, bounds.end_epoch_exclusive)).fetchall()
            population = [dict(r) for r in rows]
            atomic_json(OUT / f'universe_{day}.json', population)
            chosen = select(rows, excluded)
            if len(chosen) != 100:
                raise ValueError('Insufficient unseen identities for fixed cohort')
            selected.extend(dict(r, trigger_epoch=r['migrated_epoch']) for r in chosen)
            populations[day] = dict(total=len(rows), selected=len(chosen))
    selected.sort(key=lambda r: (r['migrated_epoch'], r['mint']))
    assert len({r['mint'] for r in selected}) == 200
    assert not {r['mint'] for r in selected} & excluded
    atomic_json(OUT / 'candidates.json', dict(candidates_detail=selected))
    candidate = ROOT / 'data/rl_diagnostics/real_one_step_comparison_v1/training'
    baseline = ROOT / 'data/rl_coin_agent_v6/training/cohort_seed7'
    protected = {str(p): digest(p) for p in (
        candidate/'models/final.pt', candidate/'scaler.npz',
        baseline/'models/final.pt', baseline/'scaler.npz')}
    assert protected[str(candidate/'models/final.pt')] == '1216ca21b1cba14bd9e999329c39bf2a84fc4dcbc6133e0078a31de6da2919c4'
    atomic_json(OUT / 'protocol.json', dict(created_at_unix=time.time(), dates=DATES,
        populations=populations, selection='100 deterministic hash-sampled graduates per day; no outcome or bundle-quality selection',
        excluded='All mint identities already in trajectory indices; no prior return files read',
        candidate_manifest_sha256=digest(OUT/'candidates.json'), protected_files=protected,
        archive_policy='rl_curve_source_v1', horizon_seconds=86400,
        representation='observed-clean; same features/gate/retirement as training',
        primary='Paired mean log account return, one-step versus original final, and versus flat zero',
        secondary=['median return', 'positive/negative/flat', 'worst drawdown', 'fill count',
                   'exposure', 'returns excluding largest two winners', 'per-coin peak and residual inventory'],
        evaluation='Frozen final policies; epsilon zero; original scaler; independent $500 accounts; unchanged costs',
        coverage_gate='No policy scoring until population and coverage audit; do not drop unresolved coins or equate no-data with no-gate',
        uncertainty='Bootstrap intervals by coin are descriptive; two dates do not establish regime robustness',
        scope='Later unseen-mint historical transfer check, not a Jupiter-specific or prospective live test',
        no_training=True, no_deployment=True, no_test28=True))
    return json.loads((OUT/'protocol.json').read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    os.chdir(ROOT)
    protocol = json.loads((OUT/'protocol.json').read_text()) if args.resume else prepare()
    assert digest(OUT/'candidates.json') == protocol['candidate_manifest_sha256']
    def verify():
        assert all(digest(p) == h for p, h in protocol['protected_files'].items())
    verify()
    def status(state, **extra):
        atomic_json(OUT/'status.json', dict(state=state, pid=os.getpid(), updated_at_unix=time.time(), **extra))
    if not args.execute:
        status('prepared_not_started')
        print(json.dumps(protocol, indent=2))
        return
    def run(day, stage, command):
        marker = OUT / f'{day}.{stage}.complete.json'
        if marker.exists():
            return
        log = OUT / f'{day}.{stage}.log'
        with log.open('a') as stream:
            child = subprocess.Popen([sys.executable, '-u', *command], stdout=stream, stderr=subprocess.STDOUT)
            while child.poll() is None:
                status(stage, date=day, child_pid=child.pid, log=str(log))
                time.sleep(5)
            if child.returncode:
                raise RuntimeError(f'{day} {stage} failed with {child.returncode}; see {log}')
        verify()
        atomic_json(marker, dict(command=command, completed_at_unix=time.time()))
    try:
        for day in DATES:
            run(day, 'bundle', ['ml_pipeline/backfill_bundle_state.py', '--start-date', day,
                '--candidate-manifest', str(OUT/'candidates.json'), '--horizon-seconds', '86400',
                '--workers', '4', '--execute'])
            run(day, 'materialize', ['-m', 'rl_trader.curve_corpus', '--candidate-manifest',
                str(OUT/'candidates.json'), '--date', day, '--horizon-seconds', '86400',
                '--archive-policy', 'rl_curve_source_v1', '--representation', 'observed-clean',
                '--output', str(OUT/'reports'/f'{day}.json'), '--trajectory-store', str(OUT/'market')])
        counts = {day: json.loads((OUT/'reports'/f'{day}.json').read_text())['counts'] for day in DATES}
        verify()
        status('awaiting_coverage_review_not_evaluated', counts=counts)
    except Exception as exc:
        status('failed', error=repr(exc))
        raise


if __name__ == '__main__':
    main()
