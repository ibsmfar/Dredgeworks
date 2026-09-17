"""Repair fixed validation membership without selecting by price outcomes."""
from dataclasses import asdict
import argparse
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from .corpus_queue import atomic_json
from .fresh_validation_prepare import OUT, ROOT, DATES, digest
from .historical_plan import RepairWindow, store_plan

POLICY = 'rl_observed_fresh_validation24h_v1'
STATE = OUT / 'repair24h'
ARCHIVE = Path('/Volumes/Seagate Backup Plus Drive/ML')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    os.chdir(ROOT)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE/'owner.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        protocol = json.loads((OUT/'protocol.json').read_text())
        def verify():
            assert digest(OUT/'candidates.json') == protocol['candidate_manifest_sha256']
            assert all(digest(p) == h for p, h in protocol['protected_files'].items())
        verify()
        sources = {str(OUT/'reports'/f'{day}.json'): digest(OUT/'reports'/f'{day}.json') for day in DATES}
        results = [r for path in sources for r in json.loads(Path(path).read_text())['results']]
        seeds = json.loads((OUT/'candidates.json').read_text())['candidates_detail']
        assert len(results) == 200 and {r['mint'] for r in results} == {s['mint'] for s in seeds}
        complete = {r['mint'] for r in results if r['status'] == 'terminal' and r.get('pre_activation_history_complete')}
        selected = [s for s in seeds if s['mint'] not in complete]
        windows = [RepairWindow(s['mint'], s['pool'], s['migrated_epoch'], s['migrated_epoch'],
                               s['migrated_epoch'], s['migrated_epoch']+86400, 0) for s in selected]
        plan = dict(policy_version=POLICY, horizon_seconds=86400, candidates_detail=selected,
                    windows_detail=[asdict(w) for w in windows], source_reports=sources,
                    preserved_complete_mints=sorted(complete),
                    reason='All nonterminal or incomplete-prehistory identities, including provisional no-gate; no return selection')
        if (STATE/'plan.json').exists():
            assert json.loads((STATE/'plan.json').read_text()) == plan
        else:
            atomic_json(STATE/'plan.json', plan)
        def status(phase, **extra):
            atomic_json(STATE/'status.json', dict(state=phase, pid=os.getpid(), updated_at_unix=time.time(), **extra))
        if not args.execute:
            status('planned_not_started', repairs=len(selected), preserved=len(complete))
            print(json.dumps(dict(repairs=len(selected), preserved=len(complete))))
            return
        def run(day, stage, command):
            marker = STATE/f'{day}.{stage}.complete.json'
            if marker.exists():
                assert json.loads(marker.read_text())['command'] == command
                return
            log = STATE/f'{day}.{stage}.log'
            with log.open('a') as stream:
                child = subprocess.Popen([sys.executable, '-u', *command], stdout=stream, stderr=subprocess.STDOUT)
                while child.poll() is None:
                    status(stage, date=day, child_pid=child.pid, log=str(log))
                    time.sleep(5)
                if child.returncode:
                    raise RuntimeError(f'{stage} {day} exit {child.returncode}; inspect {log}')
            verify()
            atomic_json(marker, dict(command=command, completed_at_unix=time.time()))
        try:
            db = ROOT/'data/ml_universe/universe.sqlite'
            with sqlite3.connect(db) as connection:
                connection.execute('PRAGMA busy_timeout=60000')
                existing = connection.execute('SELECT count(*) FROM enrichment_windows WHERE policy_version=?',(POLICY,)).fetchone()[0]
                if not existing:
                    store_plan(connection, POLICY, windows, replace=False)
                else:
                    actual = set(connection.execute('SELECT mint,pool,start_epoch,end_epoch_exclusive FROM enrichment_windows WHERE policy_version=?',(POLICY,)))
                    assert actual == {(w.mint,w.pool,w.start_epoch,w.end_epoch_exclusive) for w in windows}
            # The existing date/policy selector now restricts fingerprint work
            # to this exact repair membership, and only missing fingerprints.
            scratch = str(STATE/'raw_day_shards')
            for day in DATES:
                run(day,'fingerprint',['ml_pipeline/backfill_bundle_fingerprints.py','--start-date',day,
                    '--policy-version',POLICY,'--workers','4'])
                run(day,'fetch',['ml_pipeline/spool_enrichment_sharded.py','--ml-db',str(db),
                    '--spool-dir',scratch,'--policy-version',POLICY,'--start-date',day,'--days','1',
                    '--workers','8','--compression-workers','4','--queue-pages','128','--commit-pages','32',
                    '--commit-interval-seconds','0.5','--timeout','30','--retries','5','--execute'])
                run(day,'archive',['ml_pipeline/archive_day_shard.py','--ml-db',str(db),
                    '--scratch-dir',scratch,'--archive-root',str(ARCHIVE),'--policy-version',POLICY,
                    '--date',day,'--payload-projection','helius-full-transaction-v1'])
                run(day,'bundle',['ml_pipeline/backfill_bundle_state.py','--start-date',day,
                    '--candidate-manifest',str(STATE/'plan.json'),'--horizon-seconds','86400','--workers','4','--execute'])
                run(day,'materialize',['-m','rl_trader.curve_corpus','--candidate-manifest',str(STATE/'plan.json'),
                    '--date',day,'--horizon-seconds','86400','--archive-policy',POLICY,
                    '--representation','observed-clean','--output',str(STATE/'reports'/f'{day}.json'),
                    '--trajectory-store',str(STATE/'market')])
            verify()
            status('awaiting_final_coverage_review_no_scoring')
        except Exception as exc:
            status('failed', error=repr(exc))
            raise


if __name__ == '__main__':
    main()
