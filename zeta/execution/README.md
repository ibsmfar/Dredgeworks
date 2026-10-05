# Zeta execution engine

Continuation guide: [../HANDOFF_2026-10-05.md](../HANDOFF_2026-10-05.md).

Status: implemented and offline-tested; provider connectivity verified. **Not live-validated or launched.** Twenty-three tests pass, including 300 causal feature references and 1,000 frozen prediction fixtures. Do not interpret that as proof of obtainable fills or sub-second execution.

## Components

- `config.py`: explicit secret loading, private wallet permissions, pilot settings. No shell sourcing.
- `market.py`, `pump_events.py`, `versions.py`, `transport.py`: processed transaction subscription, migration discovery, PumpSwap event decoding, deduplication, version-aware JSON normalization. Legacy/v0/v1 reads; unknown layouts/versions fail instead of becoming inactivity.
- `features.py`, `model.py`: independent NumPy feature calculation and hash-pinned 550-round LightGBM inference. No old research or Torch runtime imports.
- `engine.py`, `ledger.py`: per-entry inventory, global pending-buy reservations, fixed half-wallet funding, separate fees, timeout exits independent of swaps, idempotent fills and unknown-outcome handling. Durable own-order records only.
- `broker.py`: Jupiter V2 raw-instruction construction, restricted ancillary instructions, finite quote/fee guards, simulation, v0 signing and Helius submission. Sending v0 remains valid; reading v1 is separate.
- `runtime.py`: feed, price refresh, position workers, exit timer and restart reconciliation. Same-mint sends serialize. Stale queued buys cancel. Exits take priority over accepting more entries.
- `report.py`: read-only ledger metrics; missing measurements remain missing.

## Commands (repository root)

```sh
zeta/.venv/bin/python -m unittest discover -s zeta/execution/tests -v
zeta/.venv/bin/python -m zeta.execution doctor
zeta/.venv/bin/python -m zeta.execution.preflight
```

`doctor` is local only. `preflight` makes bounded read-only requests, tests the v1 subscription and pins the funding baseline once. It never submits a transaction. Secrets are never printed. `runtime/funding.json` pins initial balance; deposits/restarts do not enlarge the allowance.

`python -m zeta.execution run` defaults to paper and requires explicit `--slippage-bps`, `--max-fee-lamports`, `--max-setup-lamports`. `--live` requests real signing/submission, but currently refuses to run because `readiness.json` is not cleared. Do not flip that flag without resolving its technical checks. Do not invoke it until the following readiness checks are satisfied. No live or continuous paper process was started during implementation.

## Remaining live-readiness checks

1. Agree finite slippage, per-attempt network fee and setup-deposit ceilings. These have deliberately not been guessed as an approved live policy.
2. Observe a short live-feed paper session, including a real new graduation; verify production event coverage, ordering, FX freshness, feature latency and queue behavior. Unit tests and subscription ACK alone cannot establish this.
3. Exercise the actual swap builder with unsigned/non-submitted real quotes and simulation. A read-only Jupiter V2 SOL/USDC build request returned the expected schema successfully, but the actual signer/account mapping has not yet been production-validated. Complete quote-to-instruction minimum-output verification before live signing; simulation is not a substitute for that check.
4. Exercise restart and network-loss recovery with provider responses. Unknown positions retain reservations. Existing holdings with unexplained balance changes or rent refunds require reconciliation; they are not silently booked as proceeds.

The engine intentionally does not reconstruct incomplete market history after a disconnect: old coins lose entry eligibility; new graduations can initialize cleanly. Existing positions retain exit management. It initially watches the PumpSwap program plus migration account, which includes traffic outside tracked coins; bandwidth must be measured before treating this subscription as a full-month cost estimate.

SOL/USD used for model features is fixed at observed graduation, while sizing uses refreshed SOL/USD. The frozen preparation used its recorded per-day reference. This live source difference must be documented/measured during parity validation. The extracted arithmetic itself matches reference fixtures, including its floating-point variance behavior.

Minimal local order journaling is durable before submission. Unlike optional raw-data archiving, losing that journal stops new submissions. External-drive archiving is absent. Time-to-fill is reported from locally observed events and coarse block timestamps separately; no invented millisecond chain timestamps.

## Isolation and reproducibility

Environment: `zeta/.venv`, dependencies pinned in `requirements.lock`; recreate using `python3 -m venv zeta/.venv` then its pip `install -r zeta/execution/requirements.lock`. TLS uses the verified Certifi trust bundle, not disabled certificate verification.

`tests/reference_generator.py` is an offline-only historical reference generator run with `.venv-rl` and is never imported into execution. It imports the old feature preparation solely to make test fixtures. `pump_events.py` was extracted from `rl_trader/pumpswap_events.py` with its base58 dependency replaced locally; it retains strict known-layout decoding. Current provider events still need the live-readiness check above.

### Live feed checkpoint, 2026-10-05

23 offline tests pass. Updated Buy/Sell holder reward fields and CreatePool creator fee fields from the official PumpSwap IDL. A bounded mainnet probe still found 7 decoding errors among 20 transactions: an observed BuyEvent has 8 bytes beyond that published schema. Unknown suffixes remain rejected; do not silently truncate. Live execution remains disabled until schema semantics and remaining readiness checks are resolved. No transactions signed or sent by the probes.
