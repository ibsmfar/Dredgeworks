# Offline copy of the first 200-coin cohort

Completed and verified September 18, 2026: 1,584,877,715 compressed record bytes
(about 1.6 GB), 8,151 pages, 805,200 archived transaction records. All 200 coins
retain their original split membership and complete archived observation windows.
One guarded offline replay (external `/Volumes/` file access rejected) reproduced
the first coin's exact original inspection: 5,040 swaps and 4,911 valid targets.
All page checksums/chains/coverage/JSON records verified locally for all coins.
All 36 existing regression tests pass. No training was performed during this copy.

Folder: `alpha/generated/emerald_cohort_200_local/` on the Mac, excluded from Git.
`manifest.json` must have `status: verified` before use. Original external-drive
archives are untouched. Includes all selected archive pages for the original
100 training / 50 validation / 50 test coins, including the four unscorable coins.
No excluded/replacement coins are substituted.

Raw compressed HSP3 records are copied byte-for-byte into one file per coin;
not reconstructed JSON or a feature-only dataset. Source record checksums, copied
file SHA-256 hashes, page chains, coverage bounds and local JSON decoding are
verified. Manifest maps new local offsets and preserves original cohort inspection,
FX provenance and splits. Daily FX JSON and trial config are copied alongside it.
This is a deliberate local raw-data copy authorized for offline experiments.

Python access (no external archive or universe database lookup):

```python
from alpha.gru.local_cohort import sources
for source, metadata in sources('alpha/generated/emerald_cohort_200_local', 'train'):
    for swaps in source.transactions():
        pass  # Existing chronological decoder, now backed by local files.
```

The trainer now accepts `--local-cohort` and `--output`. Example for a FUTURE
explicitly requested fresh experiment, not executed during copying:

```sh
.venv-rl/bin/python -m alpha.gru.run_multicoin --execute-training \
  --local-cohort alpha/generated/emerald_cohort_200_local \
  --output alpha/generated/offline_experiment_001
```

Existing training weights remain in `alpha/generated/multicoin_100_50_50_run_v1/training/`.
The original test set has already been evaluated. It can be reused for exploratory
diagnostics, but then cannot substantiate fresh untouched-test claims after tuning.
No training is started by copying, importing, or reading the local corpus.
