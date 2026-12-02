# Repository Guidelines

This repository holds the Dredgeworks Solana market-data, protocol-decoding, and execution-testing codebase.

## Operational boundaries

- Do not launch collectors, start training runs, spend API credits, submit live orders, or access external archive drives unless explicitly instructed.
- Never read, print, or commit credentials, private keys, or API-key-bearing URLs.
- Preserve completed research outputs, frozen snapshots, and checksum-locked historical scripts (such as `zeta/research/downside_v3/run.py`); do not rewrite recorded hashes simply to make checks pass.
- Tree-specific guidelines in `zeta/AGENTS.md` and `past_experiments/alpha/AGENTS.md` remain applicable within those directories.

## Architecture conventions

- **`core/`** is the canonical shared Python library with subpackages `util/`, `decoding/`, `readers/`, `ingestion/`, `prices/`, and `ml/`.
- Keep package initializers lightweight: `core/decoding`, `core/readers`, and `core/prices` must stay importable without PyTorch or experiment packages.
- Keep `zeta/execution/` isolated from research, replay, and PyTorch modules.
- Preserve explicit historical protocol schemas (e.g., September vs. October PumpSwap IDL layouts in `core/decoding/pumpswap.py`); fail closed on unknown trailing bytes.
- Historical strategies live under `past_experiments/` (`alpha/`, `forecasting/`, `ml_lab/`, `rl_trader/`, `analysis/`). Backfill and capture tooling lives under `tools/acquisition/` and `acquisition_sprint_20260907/`.
- Project documentation and dossiers live under `docs/` (see `docs/zeta/handoff/20261020_final_dossier/DOSSIER.txt` for the final research summary and `docs/shared_components/COMPONENTS.txt` for the shared-module inventory).

## Verification

Run the offline test suites before committing changes:

```sh
cargo test
cargo test --manifest-path watcher/Cargo.toml
PYTHONPATH="$PWD:$PWD/tools/acquisition:$PWD/past_experiments:$PWD/past_experiments/forecasting" .venv-ml/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv-ml/bin/python -m unittest discover -s zeta/research/causal_replay/tests
PYTHONPATH="$PWD" zeta/.venv/bin/python -m unittest discover -s zeta/execution/tests
```
