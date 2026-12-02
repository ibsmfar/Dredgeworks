# Dredgeworks

[![CI](https://github.com/ibsmfar/Dredgeworks/actions/workflows/ci.yml/badge.svg)](https://github.com/ibrahim/Dredgeworks/actions/workflows/ci.yml)

A Solana market-data, protocol-decoding, and execution-testing system built in **Rust** and **Python**.

Originally built to study short-lived Pump.fun / PumpSwap tokens, the repository spans low-latency WebSocket and LaserStream ingestion, transactional SQLite storage, fail-closed binary IDL decoding, an isolated execution state machine with strict accounting invariants, and causal historical replay.

## Systems highlights

- **Async Rust ingestion & persistence** ([src/collector.rs](src/collector.rs), [src/storage.rs](src/storage.rs), [watcher/](watcher/)): `tokio` WebSocket and Helius LaserStream collectors with bounded channels/backpressure, exponential reconnect backoff, `zstd`-compressed raw payloads, and transactional SQLite WAL writes (exact decimal text for on-chain `u64` amounts).
- **Fail-closed protocol decoding & verified archive readers** ([core/decoding/pumpswap.py](core/decoding/pumpswap.py), [core/readers/](core/readers/)): explicit versioned binary IDL layouts (`September` vs. `October` PumpSwap fee suffixes) that reject unknown trailing bytes rather than silently misparsing, paired with checksummed compressed shards, slot ordering, and bounded loading.
- **Money-safe execution engine & causal replay** ([zeta/execution/engine.py](zeta/execution/engine.py), [zeta/execution/causal_policy.py](zeta/execution/causal_policy.py), [zeta/research/causal_replay/](zeta/research/causal_replay/)): globally serialized reservations, idempotent fill handling, explicit `UNKNOWN` vs. `FAILED` transport semantics (timeouts never release reserved capital or inventory), exact integer AMM/fee math separating physical vs. locked fee reserves, and strict ledger invariants enforced on every commit.
- **Data acquisition & integrity tooling** ([acquisition_sprint_20260907/continuous_first12h/README.md](acquisition_sprint_20260907/continuous_first12h/README.md), [tools/acquisition/](tools/acquisition/)): resumable RPC backfill queues with atomic policy claims, disk/memory admission reserves, checksum manifests, and recovery checks (39,226-mint first-12-hour corpus plan).

## Research outcome

The project evolved from rule-based strategies into supervised learning (GRUs, LightGBM) and reinforcement learning. The final phase, **Zeta**, tested whether short-horizon price-move predictions could survive real fees, liquidity limits, latency, and failed fills.

Correcting price-barrier labels (post-swap marginal pool price vs. historical swap-average price) improved ranking in matched comparisons, **without making the tested execution policies profitable**. Adverse fill selection (~48% failed buys on positive-label signals vs. ~27% on negatives), round-trip fees, and stop overshoots overwhelmed gross predictive lift. No durable executable edge was established, and the strategy was not deployed to live trading.

The [final Zeta dossier](docs/zeta/handoff/20261020_final_dossier/DOSSIER.txt) records the full findings, corrections, and limitations; its [experiment index](docs/zeta/handoff/20261020_final_dossier/EXPERIMENT_INDEX.json) maps the underlying artifacts.

## Repository map

| Folder | Responsibility |
|---|---|
| `src/` | Rust WebSocket/LaserStream collectors, WAL storage, paper-trading, and replay binaries |
| `watcher/` | Independent read-only Rust wallet-observation collector |
| `core/` | Shared Python ingestion, fail-closed binary decoding, archive readers, price features, ML helpers, and utilities |
| `zeta/` | Isolated execution engine (`execution/`), causal replay (`research/causal_replay/`), and latest supervised-ML research |
| [`past_experiments/`](past_experiments/) | Earlier Alpha (GRU/LightGBM), forecasting, candidate ML, recurrent RL, and analysis packages |
| [`tools/acquisition/`](tools/acquisition/) | Historical RPC backfills, live LaserStream capture, and corpus maintenance |
| `acquisition_sprint_20260907/` | Corpus acquisition plans, admission checks, and queue supervisors |
| `tests/` | Shared-component, decoder parity, and repository-layout verification suites |
| `docs/`, `reports/` | Architecture notes, research dossiers, and saved reports |

## Architecture

```mermaid
flowchart LR
    A["Solana RPC / LaserStream"] --> B["Rust Collectors & Backfill (src/, tools/acquisition/)"]
    B --> C["SQLite WAL + zstd / HSP3 Shards"]
    C --> D["Decoding & Readers (core/)"]
    D --> E["Research & Causal Replay (zeta/research/)"]

    F["Solana Enhanced WS"] --> G["Execution Engine (zeta/execution/)"]
    G --> H["SQLite Order Ledger"]
```

The system intentionally separates **offline data/research** from **live execution**:

- **Offline ingestion & replay path:** Rust collectors ([src/collector.rs](src/collector.rs), [src/storage.rs](src/storage.rs)) and resumable Python backfill workers ([core/ingestion/backfill.py](core/ingestion/backfill.py), [tools/acquisition/](tools/acquisition/)) persist raw Solana payloads into WAL SQLite (`zstd`-compressed) and checksummed HSP3 day shards. Shared readers ([core/readers/](core/readers/)) verify checksums and slot ordering, [core/decoding/pumpswap.py](core/decoding/pumpswap.py) decodes binary Anchor CPI events (failing closed on unknown schema suffixes), and [zeta/research/causal_replay/](zeta/research/causal_replay/) replays policies with modeled latency, fees, and slippage.
- **Isolated execution path:** [zeta/execution/](zeta/execution/) runs without importing research, replay, or PyTorch modules. Live pool events arrive over sanitized Enhanced WebSockets ([core/ingestion/live.py](core/ingestion/live.py), [zeta/execution/transport.py](zeta/execution/transport.py)), update rolling features ([zeta/execution/features.py](zeta/execution/features.py)), pass integer AMM impact/liquidity checks ([zeta/execution/causal_policy.py](zeta/execution/causal_policy.py)), and commit every reservation, submission, and fill through the single-writer order ledger ([zeta/execution/engine.py](zeta/execution/engine.py), [zeta/execution/ledger.py](zeta/execution/ledger.py)) with rollback on journal failure.

## Run tests offline

All test suites below run completely offline against local/synthetic fixtures (no RPC calls, collection, or trading) and are verified in [GitHub Actions CI](.github/workflows/ci.yml).

### Rust (root crate + watcher — 169 tests)

```sh
cargo test
cargo test --manifest-path watcher/Cargo.toml
```

### Zeta execution engine (Python 3.10 — 183 tests)

```sh
python3.10 -m venv zeta/.venv
zeta/.venv/bin/python -m pip install -r zeta/execution/requirements.lock
PYTHONPATH="$PWD" zeta/.venv/bin/python -m unittest discover -s zeta/execution/tests
```

### Shared core, decoding & causal replay (Python 3.10 — 58 tests)

```sh
python3.10 -m venv .venv-ml
.venv-ml/bin/python -m pip install -r past_experiments/forecasting/requirements-model.lock.txt
PYTHONPATH="$PWD:$PWD/tools/acquisition:$PWD/past_experiments:$PWD/past_experiments/forecasting" .venv-ml/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv-ml/bin/python -m unittest discover -s zeta/research/causal_replay/tests
```

Full historical research reruns also require local datasets, caches, and frozen model artifacts kept outside Git. Virtual environments, credentials, and raw SQLite databases stay local.

The [original collector guide](docs/collector.txt) retains operational details from the initial collector. For repository conventions and migration records, see [AGENTS.md](AGENTS.md) and [zeta/README.md](zeta/README.md).
