# Zeta

Canonical home for Zeta research, preserved results, and the new execution engine.

**Next agent: start with [HANDOFF_2026-10-05.md](../docs/zeta/HANDOFF_2026-10-05.md).** It covers the work since the research freeze, artifact map, pilot decisions, verified checks and exact remaining blockers.

| Location | Purpose |
|---|---|
| `research/` | Existing research, tuning, evaluation and replay code; historical defaults remain historical |
| `generated/` | Zeta experiment outputs and charts |
| `frozen/zeta_20261004_v1/` | Unmodified, checksummed reconstruction snapshot |
| `execution/` | Isolated engine implementation and tests; not live-validated or launched |

## Current model and pilot

The authoritative identity is [research/FROZEN_CURRENT.json](research/FROZEN_CURRENT.json): 550 rounds, cutoff 0.3391516388651443, model SHA256 `5915222a16d758768367b063dd43480aeb68937482d32057ce6bf267fe7d3f8f`. `research/BASELINE.json` describes an older model, not the live candidate.

[Pilot decisions](../docs/zeta/research/LIVE_PILOT_PLAN_2026-10-05.md): $0.50 entries, $5 simultaneous committed acquisition capital, a fixed maximum of half the wallet's SOL at first verified balance snapshot, split two-thirds trading and one-third fees/setup. The initial balance and fixed allowance are pinned in local `execution/runtime/funding.json`. Record real fees, slippage, latency, failed orders and bankroll; bulk transaction archiving is deferred.

[Reconstruction guide](frozen/zeta_20261004_v1/RECONSTRUCTION.md) preserves the full research history. Shared transaction readers, swap conversion, feature preparation and daily reference-price helpers now live under [../core/](../core/). Checksum-locked historical runs retain compatibility imports; historical artifact paths remain unchanged.

## Compatibility

Old `alpha/zeta`, `alpha/generated/zeta*` and `alpha/frozen/zeta*` paths are compatibility links to the files here. Existing `python -m alpha.zeta...` commands and absolute paths in saved results continue to resolve. Run historical commands from repository root. New development belongs here; do not duplicate files in the old locations.

The frozen snapshot remains byte-for-byte unchanged, including its historical paths. `REORGANIZATION_2026-10-05.json` records each move. No retraining, trading, archive access or service restart was performed for this reorganization.

## Execution implementation checkpoint

[Engine documentation](execution/README.md) and [provider/version research](../docs/zeta/execution/PROVIDER_RESEARCH_2026-10-05.md). Twenty-three offline tests pass. Read-only provider preflight passed for Helius mainnet Enhanced WSS with transaction version 1 and Jupiter price access. Wallet funding is pinned in ignored local runtime state. No transaction submitted. Production builder/stream verification and explicit execution limits remain before live launch.
