# Dredgeworks

A Solana market research system for studying short-lived tokens—from collecting
and decoding transactions to building ML datasets and testing trading policies
against execution constraints.

The project grew from rule-based trading experiments into supervised learning,
with separate GRU, LightGBM and reinforcement-learning investigations. The most
recent work, Zeta, examined whether predictions of short-term price moves could
survive fees, liquidity limits, latency and failed execution.

## What was built

- **Collection and storage:** Rust WebSocket collectors with bounded queues,
  reconnect handling and transactional SQLite writes; Python acquisition tools
  with resumable pagination, compressed shards, checksums and recovery checks.
  The [Emerald acquisition plan](acquisition_sprint_20260907/continuous_first12h/README.md)
  defines a population of 39,226 tokens and continuous primary-pool request windows.
- **Research infrastructure:** verified transaction readers, ordered event
  decoding, causal price lookups, rolling features, chronological evaluation,
  equal-coin scoring and checksummed experiment records.
- **ML and execution testing:** feature and target audits, GRU and LightGBM
  experiments, paper-trading engines and execution-aware replay. Corrections
  distinguished historical trade-average prices, post-transaction pool prices
  and the prices obtainable for an actual order.

## Research outcome

Correcting price-barrier labels improved prediction in a matched comparison,
without making the tested execution policies profitable. No durable,
independently validated executable edge was established. Selected positive
simulation results remained fragile and were influenced by repeated evaluation.

The [final Zeta dossier](docs/zeta/handoff/20261020_final_dossier/DOSSIER.txt)
records the findings, corrections and limitations. Its
[experiment index](docs/zeta/handoff/20261020_final_dossier/EXPERIMENT_INDEX.json)
links the underlying artifacts. Older reports describe earlier stages and may
contain conclusions superseded by this record.

## Explore the code

For a short path through the implementation:

1. [Rust collector](src/collector.rs) and [storage](src/storage.rs): ingestion,
   backpressure and persistence.
2. [Shared readers](core/readers/) and [transaction decoder](core/decoding/pumpswap.py):
   integrity checks, bounded loading, transaction ordering and versioned schemas.
3. [Zeta execution](zeta/execution/) and [causal replay](zeta/research/causal_replay/):
   execution state, order handling and historical policy evaluation.

| Folder | Responsibility |
|---|---|
| `core/` | Shared Python code: `util`, `decoding`, `readers`, `prices` and `ml` |
| `src/` | Rust collection, storage, paper-trading and replay implementations |
| `zeta/` | Later supervised-ML research, execution code and preserved experiment outputs |
| [`past_experiments/`](past_experiments/) | Earlier Alpha, candidate-ML, recurrent-RL and rule-based/wallet research |
| `acquisition_sprint_20260907/` | Corpus acquisition plans, supervisors and integrity tooling |
| `ml_pipeline/` | Acquisition, materialization and earlier trajectory-model tooling |
| `watcher/` | Read-only wallet-observation collector |
| `scripts/` | Operational launchers and research helpers |
| `tests/` | Shared-component, compatibility and repository-layout checks |
| `docs/`, `reports/` | Research documentation, dossiers and saved reports |

The old `alpha/`, `ml_lab/`, `rl_trader/` and `analysis/` paths remain compatibility
links. Their code lives in `past_experiments/`; existing commands and saved artifact
paths continue to resolve.

## Run the component checks

For a fresh Git checkout, using Python 3.10:

```sh
python3.10 -m venv .venv-ml
.venv-ml/bin/python -m pip install -r ml_pipeline/requirements-model.lock.txt
PYTHONPATH="$PWD:$PWD/ml_pipeline" .venv-ml/bin/python -m unittest discover -s tests
```

These checks use synthetic/local fixtures and do not start collection or trading.
They cover shared decoding, archive integrity, causal price/label behavior,
compatibility imports and source-path resolution. Zeta's execution tests have
[separate dependencies](zeta/execution/requirements.lock).

Full historical experiments also require their recorded datasets, caches and
model artifacts; this checkout is not a self-contained reproduction of every
run. Virtual environments, credentials and raw database files stay local.

The [original collector and early paper-trading guide](docs/collector.txt) retains
the operational details previously in this README. To continue development,
start with [AGENTS.md](AGENTS.md) and the relevant research record.
