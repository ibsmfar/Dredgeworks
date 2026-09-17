"""Rebuild only unresolved decoder identities; never select by returns."""
import json
import subprocess
import sys
from pathlib import Path
from .corpus_queue import atomic_json
from .fresh_validation_prepare import OUT, digest


def main():
    protocol = json.loads((OUT / 'protocol.json').read_text())
    assert all(digest(p) == h for p, h in protocol['protected_files'].items())
    repair = json.loads((OUT / 'repair24h/plan.json').read_text())
    results = [r for day in protocol['dates'] for r in
               json.loads((OUT / f'decoder_v2/reports/{day}.json').read_text())['results']]
    bad = {r['mint'] for r in results if r['status'] == 'source_decode_repair_required'}
    root = OUT / 'decoder_v3'
    root.mkdir(exist_ok=False)
    manifest = root / 'candidates.json'
    atomic_json(manifest, {'candidates_detail': [s for s in repair['candidates_detail'] if s['mint'] in bad]})
    for day in protocol['dates']:
        if not any(r['mint'] in bad for r in json.loads((OUT / f'decoder_v2/reports/{day}.json').read_text())['results']):
            continue
        command = [sys.executable, '-u', '-m', 'rl_trader.curve_corpus',
                   '--candidate-manifest', str(manifest), '--date', day,
                   '--horizon-seconds', '86400', '--archive-policy', 'rl_observed_fresh_validation24h_v1',
                   '--representation', 'observed-clean', '--output', str(root / f'{day}.json'),
                   '--trajectory-store', str(root / 'market')]
        with (root / f'{day}.log').open('w') as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    atomic_json(root / 'complete.json', {'state': 'decoder_rebuild_complete_not_evaluated', 'mints': sorted(bad)})


if __name__ == '__main__':
    main()
