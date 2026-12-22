# Dredgeworks

[![CI](https://github.com/ibsmfar/Dredgeworks/actions/workflows/ci.yml/badge.svg)](https://github.com/ibsmfar/Dredgeworks/actions/workflows/ci.yml)

Solana market-data ingestion, binary protocol decoding, and execution-testing codebase written in Rust and Python.

Built to study short-lived Pump.fun and PumpSwap tokens end-to-end: capturing live chain data, decoding raw on-chain swap events, testing ML models against historical replay with fees and slippage, and verifying order accounting in an isolated execution engine.

## Research outcome

The project progressed from rule-based strategies to supervised models (GRUs, LightGBM) and reinforcement learning. The final phase (**Zeta**) tested whether short-horizon price predictions held up after real fees, liquidity limits, latency, and failed transactions.

Fixing the target labels (using post-swap marginal pool price instead of historical swap-average price) improved model ranking, but none of the tested policies were profitable after execution costs. Failed buys skewed heavily toward positive signals (~48% failed on positive signals vs. ~27% on negatives), and round-trip fees plus stop overshoots wiped out the gross edge. Because no durable live edge was found, the strategy was not deployed to live trading.

Full results and limitations are documented in [docs/zeta/handoff/20261020_final_dossier/DOSSIER.txt](docs/zeta/handoff/20261020_final_dossier/DOSSIER.txt) and indexed in [EXPERIMENT_INDEX.json](docs/zeta/handoff/20261020_final_dossier/EXPERIMENT_INDEX.json).

## Architecture

```mermaid
flowchart LR
    A["Solana RPC / LaserStream"] --> B["Rust Collectors & Backfill (src/, tools/acquisition/)"]
    B --> C["SQLite + zstd / HSP3 Shards"]
    C --> D["Decoding & Readers (core/)"]
    D --> E["Research & Causal Replay (zeta/research/)"]

    F["Solana Enhanced WS"] --> G["Execution Engine (zeta/execution/)"]
    G --> H["SQLite Order Ledger"]
```

Offline research and live execution are deliberately separated:

- **Ingestion, decoding & replay:** Rust collectors ([src/collector.rs](src/collector.rs), [src/storage.rs](src/storage.rs)) and resumable Python backfill workers ([core/ingestion/backfill.py](core/ingestion/backfill.py), [tools/acquisition/](tools/acquisition/)) capture raw payloads with bounded queues, reconnect backoff, and `zstd` compression into SQLite and checksummed HSP3 day shards (exact decimal text for `u64` on-chain amounts). Shared readers ([core/readers/](core/readers/)) check shard hashes and slot order, [core/decoding/pumpswap.py](core/decoding/pumpswap.py) decodes versioned PumpSwap binary layouts and rejects unrecognized trailing bytes instead of silently misparsing, and [zeta/research/causal_replay/](zeta/research/causal_replay/) replays policies with modeled latency, fees, and slippage.
- **Isolated execution engine:** [zeta/execution/](zeta/execution/) has no imports from research, replay, or PyTorch. Incoming pool updates ([core/ingestion/live.py](core/ingestion/live.py), [zeta/execution/transport.py](zeta/execution/transport.py)) update rolling features ([zeta/execution/features.py](zeta/execution/features.py)), run integer AMM fee/impact checks ([zeta/execution/causal_policy.py](zeta/execution/causal_policy.py)), and record every reservation, submission, and fill in a single-writer SQLite ledger ([zeta/execution/engine.py](zeta/execution/engine.py), [zeta/execution/ledger.py](zeta/execution/ledger.py)). Balances are locked before order submission, network timeouts stay unresolved instead of prematurely freeing funds, and ledger writes roll back in-memory state if a commit fails.

## Repository layout

| Folder | What it does |
|---|---|
| `src/` | Rust WebSocket/LaserStream collectors, SQLite storage, paper-trading, and replay binaries |
| `watcher/` | Standalone read-only Rust wallet-tracking collector |
| `core/` | Shared Python ingestion, binary protocol decoders, archive readers, price features, and utilities |
| `zeta/` | Isolated execution engine (`execution/`), causal replay (`research/causal_replay/`), and latest ML research |
| [`past_experiments/`](past_experiments/) | Earlier Alpha (GRU/LightGBM), forecasting, ML, RL, and analysis code |
| [`tools/acquisition/`](tools/acquisition/) | Historical RPC backfill scripts, live LaserStream capture, and dataset maintenance |
| `acquisition_sprint_20260907/` | Corpus backfill queue supervisor and data-integrity checks |
| `tests/` | Shared-library, decoder parity, and repo-layout tests |
| `docs/`, `reports/` | Architecture notes, research dossiers, and saved reports |

## Running tests offline

All tests run offline against local/synthetic fixtures (no RPC calls, collection, or live trading) and run automatically in [GitHub Actions CI](.github/workflows/ci.yml).

### Rust (root crate + watcher, 169 tests)

```sh
cargo test
cargo test --manifest-path watcher/Cargo.toml
```

### Zeta execution engine (Python 3.10, 183 tests)

```sh
python3.10 -m venv zeta/.venv
zeta/.venv/bin/python -m pip install -r zeta/execution/requirements.lock
PYTHONPATH="$PWD" zeta/.venv/bin/python -m unittest discover -s zeta/execution/tests
```

### Shared core, decoding & causal replay (Python 3.10, 58 tests)

```sh
python3.10 -m venv .venv-ml
.venv-ml/bin/python -m pip install -r past_experiments/forecasting/requirements-model.lock.txt
PYTHONPATH="$PWD:$PWD/tools/acquisition:$PWD/past_experiments:$PWD/past_experiments/forecasting" .venv-ml/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv-ml/bin/python -m unittest discover -s zeta/research/causal_replay/tests
```

Full historical research reruns require the local datasets, caches, and model files kept outside Git. Virtual environments, credentials, and raw SQLite databases stay local.

See [docs/collector.txt](docs/collector.txt) for original collector notes, and [AGENTS.md](AGENTS.md) / [zeta/README.md](zeta/README.md) for codebase conventions.
