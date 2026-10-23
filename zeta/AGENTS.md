# Zeta workspace

- Read README.md, research/FROZEN_CURRENT.json and ../docs/zeta/research/LIVE_PILOT_PLAN_2026-10-05.md first. Later direct user decisions take precedence.
- This top-level directory is the canonical Zeta home. Old Alpha Zeta paths are compatibility links, not duplicate implementations.
- Preserve frozen snapshots and completed outputs. Do not edit snapshots, retrain, change features/cutoffs or restart old jobs as part of engine work.
- Keep execution separate from research. Do not import research supervisors, replay modules or GRU/PyTorch modules into the live process. Extract only necessary logic and verify feature/prediction parity against preserved evidence.
- Pin the model hash, exact cutoff and feature order explicitly. No fallback to BASELINE.json or discovery by newest filename.
- Use an explicit configuration loader with secret redaction. Never print wallet secrets, API keys or credential-bearing URLs. Keys stay outside the repository.
- Respect the fixed wallet reserve and separate fee allocation. Pending buys reserve capacity. Unknown transaction outcomes must be reconciled before replacements. Each entry has its own inventory and timeout; exits remain managed until resolved.
- No bulk external-drive storage in the pilot. Preserve Apple's read-only mount; do not repair or modify the archive.
- Keep own-order recovery and execution measurements. Equal-coin model metrics; actual cash-flow sums for dollar PnL. Distinguish simulation, implemented behavior and measured live results.
- Organization and implementation do not themselves mean a live engine has been launched. Do not purchase services or initiate trades from a housekeeping command.
