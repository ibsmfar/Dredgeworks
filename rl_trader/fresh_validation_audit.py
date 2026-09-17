"""Freeze population/coverage/trajectory evidence before opening policy results."""
from collections import Counter
from datetime import date
import json
from pathlib import Path
import sqlite3
import numpy as np
from archive_training_source import iter_day_pages
from archive_day_shard import manifest_path
from .fresh_validation_prepare import OUT, digest
from .historical_materialize import load_coverage
from .trajectory import TrajectoryStore
from .corpus_queue import atomic_json

ARCHIVE = Path('/Volumes/Seagate Backup Plus Drive/ML')


def main():
    protocol = json.loads((OUT/'protocol.json').read_text())
    assert digest(OUT/'candidates.json') == protocol['candidate_manifest_sha256']
    assert all(digest(p) == h for p, h in protocol['protected_files'].items())
    assert (OUT/'decoder_v3/complete.json').exists()
    seeds = {s['mint']: s for s in json.loads((OUT/'candidates.json').read_text())['candidates_detail']}
    preserved = set(json.loads((OUT/'repair24h/plan.json').read_text())['preserved_complete_mints'])
    entries = {}
    report_hashes = {}
    for folder, store, only in [('reports', 'market', preserved),
                               ('decoder_v2/reports', 'decoder_v2/market', set(seeds)-preserved),
                               ('decoder_v3', 'decoder_v3/market', set(seeds)-preserved)]:
        for day in protocol['dates']:
            path = OUT/folder/f'{day}.json'
            if not path.exists():
                continue
            report_hashes[str(path)] = digest(path)
            for row in json.loads(path.read_text())['results']:
                if row['mint'] in only:
                    entries[row['mint']] = (row, OUT/store)
    assert set(entries) == set(seeds) and len(entries) == 200
    assert all(r['status'] in {'terminal','no_observed_gate_activation'} for r, _ in entries.values())
    connection = sqlite3.connect('file:data/ml_universe/universe.sqlite?mode=ro', uri=True)
    verified = {}
    archive_hashes = {}
    for policy in ['rl_curve_source_v1', 'rl_observed_fresh_validation24h_v1']:
        ids = set()
        for day in protocol['dates']:
            path = manifest_path(ARCHIVE, policy, date.fromisoformat(day))
            archive_hashes[str(path)] = digest(path)
            pages = 0
            for page in iter_day_pages(archive_root=ARCHIVE, policy=policy, process_date=date.fromisoformat(day)):
                ids.add(page.window_id)
                pages += 1
                if pages % 5000 == 0:
                    print(json.dumps({'phase':'coverage_archive_verification','policy':policy,'day':day,'pages':pages}),flush=True)
            print(json.dumps({'phase':'coverage_day_complete','policy':policy,'day':day,'pages':pages}),flush=True)
        verified[policy] = ids
    audit = []
    stores = {}
    for mint, (row, root) in entries.items():
        seed = seeds[mint]
        policy = 'rl_curve_source_v1' if mint in preserved else 'rl_observed_fresh_validation24h_v1'
        end = seed['migrated_epoch'] + 86400 if row['status'] != 'terminal' else row['retired_epoch'] + 1
        coverage = load_coverage(connection,mint,[policy],seed['migrated_epoch'],end,
                                 verified_archive_windows=verified[policy],database_completed_policies=[])
        assert coverage.complete(seed['migrated_epoch'],end), (mint,'unproven coverage',end)
        item = dict(mint=mint,status=row['status'],coverage_start=seed['migrated_epoch'],coverage_end=end,
                    policy=policy,exact_intervals=[vars(i) for i in coverage.exact])
        if row['status'] == 'terminal':
            assert row['pre_activation_history_complete']
            store = stores.setdefault(str(root), TrajectoryStore(root))
            t = store.get(row['campaign_id'],verify_hash=True)
            t.validate()
            assert t.mint == mint and len(t.timestamps_ms) >= 30
            assert np.all(np.diff(t.timestamps_ms) == 1000) and np.all(t.collector_healthy)
            assert t.retirement_reason in {'five_minutes_below_70k','thirty_minutes_without_meaningful_volume'}
            shard = store.connection.execute('SELECT relative_path,sha256 FROM trajectories WHERE campaign_id=?',(t.campaign_id,)).fetchone()
            item.update(campaign_id=t.campaign_id,store=str(root),trajectory_path=str(root/shard[0]),sha256=shard[1],
                        seconds=len(t.timestamps_ms),retirement_reason=t.retirement_reason)
        audit.append(item)
    result = dict(state='audited_frozen_not_scored',scope=protocol['scope'],protocol_sha256=digest(OUT/'protocol.json'),
                  reports=report_hashes,archives=archive_hashes,verified_window_ids={p:sorted(v) for p,v in verified.items()},
                  counts=dict(Counter(r['status'] for r in audit)),population=audit)
    target=OUT/'AUDITED_POPULATION.json'
    assert not target.exists(), 'Do not overwrite frozen audit'
    atomic_json(target,result)
    print(json.dumps({'state':result['state'],'counts':result['counts']}),flush=True)


if __name__ == '__main__':
    main()
