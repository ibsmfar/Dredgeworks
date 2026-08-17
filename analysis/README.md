# Kill Trenches research pipeline

This layer reads the collector database in SQLite `query_only` mode. It never
modifies source data.

## Research contract

- Features use only information available inside `--decision-window`.
- HDBSCAN is fitted only on the chronologically earlier training partition.
- Later launches are assigned with HDBSCAN's out-of-sample prediction.
- Returns and survival are written to `outcomes.csv`; they never enter the
  feature matrix or clustering fit.
- Cluster performance is credible only when it repeats in the `test` split on
  launches with `fully_observed=1`.
- Wallet graph links are evidence, not declarations of common ownership.
  Same-launch participation is weak; same-transaction and co-signing evidence
  are stronger. Funding history will be added selectively rather than guessed.

## Setup and run

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -e analysis
./.venv/bin/kt-research \
  --database data/kill_trenches.sqlite \
  --decision-window 15 \
  --outcome-window 600
```

Each run creates an immutable timestamped directory under `analysis/artifacts/`:

- `features.csv`: decision-time launch fingerprints
- `outcomes.csv`: future price/liquidity outcomes, kept separate
- `wallet_edges.csv`: repeated participation and same-transaction relationships
- `signer_edges.csv`: co-signing evidence decoded from stored full transactions
- `clusters.csv`: train/test cluster assignments, confidence and 2D coordinates
- `cluster_summary.csv`: outcome comparison by cluster and split
- `cluster_report.html`: local visual map and outcome table
- `manifest.json`: inputs, configuration, database watermark and package versions

The default 15-second feature window matches the guaranteed detailed capture
window. A 45-second experiment is valid only for the candidate/control subset;
mixing unequal observation policies without an explicit missingness model would
bias the clusters.
