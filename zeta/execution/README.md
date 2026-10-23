# Zeta execution engine

Current October 6 prepared dispatch: CLI uses `prepared_pumpswap.py`. Managed background workers acquire/validate pool identities, batch pricing/account reads (at most 100 unique accounts per request), refresh blockhashes independently and obtain rent amounts. Ordered fresh targeted transaction balances update cached reserves between reads. Ready buys/sells construct and sign locally without per-order RPC reads, fee lookups or simulation; submission skips preflight. Both sides bypass global and same-mint dispatch/confirmation gates. Position caps, pending capital, per-lot inventory/unknown-attempt reservations and same-coin pending-exit admission policy remain in the engine. Durable order intent precedes every send.

Cold/unavailable pool preparation or an unavailable/stale blockhash produces an explicit buy build error; buys also reject stale pricing/configuration rather than waiting in a queue. Cold exits retain `EXIT_REQUIRED` and readiness is checked every 50ms without installing the previous two-second retry delay; `exit_preparation_wait_checks` records these checks. Sells use exact confirmed lot quantities and zero minimum proceeds, without requiring fresh prices or a reporting quote (`expected_output: null`). Preparation failures do not manufacture fills or release uncertain inventory. There is no hidden synchronous RPC/simulation fallback. Network/priority fees and setup are local estimates; confirmed receipts remain authoritative. SPL/Token-2022 account rents use 165/170 bytes; current deployed volume allocation observed in unsigned validation is 137 bytes. New-account creation estimates still need direct fresh-account production verification; the successful unsigned validation used existing accounts. Multiple pending orders may conservatively reserve the same not-yet-confirmed account deposit, releasing excess on confirmed receipts.

Verification: 170 offline tests including fresh-state/reference quote parity, exact unrestricted sells, zero dispatch RPC, independent 23-entry scheduling while receipts remain unknown, cold-exit readiness/retry handling, stale/reversed stream rejection and account snapshot bank consistency. Disposable-key benchmark with 23 concurrent orders per side, a temporary WAL/FULL ledger and 5,000 synthetic completed records measured p95 trigger-to-send ~97ms buy/~95ms sell. Submission was mocked at 50ms; feed/model processing and real network/landing are excluded. Unsigned mainnet buy and atomic buy/exact-quantity-sell simulations passed; local 10,000-lamport fee matched RPC. Evidence and reproducible offline benchmark: `evidence/prepared_dispatch_20261006/`. `offline_benchmark_invalid_future_trigger.json` is an invalid initial benchmark with a synthetic future exit-trigger clock; use only the corrected `offline_benchmark.json` / `offline_benchmark_with_history.json`. No real order was signed/submitted or process launched by this work. Sub-500ms real execution remains unverified.

October 6 submission latency update: shared submission and exact-byte rebroadcast now use `skipPreflight: true`, removing repeated submission simulation for buys and sells. Local construction checks and the explicit unsigned simulation remain; its returned account states still supply setup/deposit validation. This is not yet the proposed one-request execution path: account reads, blockhash retrieval, fee lookup and explicit simulation remain in the builder. Disposable-key tests verify valid signatures, durable order recording before submission, exact-byte rebroadcast and receipt-based accounting. No live run or production latency measurement was performed for this change.

October 6 builder latency update: cache pool discovery only, then validate its identity and mutable configuration against a fresh account batch for every buy/sell. Blockhash retrieval overlaps account preparation; fee lookup overlaps explicit simulation. Pending blockhash tasks are cleaned up on failure/cancellation. Subsequent orders use five RPC requests with three sequential wait stages instead of six sequential requests. A first order uses six requests with four wait stages. An isolated 50ms-per-RPC fixture measured ~205ms cold and ~156ms warm builds versus 300ms of prior sequential RPC waiting; this is synthetic evidence, not measured live execution. Evidence: `evidence/builder_latency_20261006/mock_benchmark.json`. Explicit simulation/accounting, fee/setup limits, exact sell quantities and zero sell minimum remain. The one-submission fast path still requires continuously maintained account state and replacing simulation-dependent accounting.

Latest transport update: [targeted stream implementation and 60-second check](../../docs/zeta/execution/TARGETED_STREAM_2026-10-05.md). Broad subscriptions removed from engine/probes; 38 tests pass. Activation catch-up and swap schemas remain blockers.

Latest: [October 5 production probe and corrections](../../docs/zeta/execution/VALIDATION_2026-10-05.md). 34 offline tests pass. Five-minute paper probe observed three graduations but no predictions: deployed swap schemas remain unresolved. No trades signed or sent.

Continuation guide: [../HANDOFF_2026-10-05.md](../../docs/zeta/HANDOFF_2026-10-05.md).

Status: implemented and offline-tested; provider connectivity verified. **Not live-validated or launched.** Twenty-three tests pass, including 300 causal feature references and 1,000 frozen prediction fixtures. Do not interpret that as proof of obtainable fills or sub-second execution.

## Components

- `config.py`: explicit secret loading, private wallet permissions, pilot settings. No shell sourcing.
- `market.py`, `pump_events.py`, `versions.py`, `transport.py`: processed transaction subscription, migration discovery, PumpSwap event decoding, deduplication, version-aware JSON normalization. Legacy/v0/v1 reads; unknown layouts/versions fail instead of becoming inactivity.
- `features.py`, `model.py`: independent NumPy feature calculation and hash-pinned 550-round LightGBM inference. No old research or Torch runtime imports.
- `engine.py`, `ledger.py`: per-entry inventory, global pending-buy reservations, fixed half-wallet funding, separate fees, timeout exits independent of swaps, idempotent fills and unknown-outcome handling. Durable own-order records only.
- `prepared_pumpswap.py`: current CLI PumpSwap builder with background account preparation and local dispatch. `direct_pumpswap.py` retains the reference unsigned simulation builder for validation. `broker.py` supplies shared signing/submission/reconciliation; its Jupiter builder is retained for historical tests and artifacts, not selected by the CLI. SOL/USD uses Coinbase public spot.
- `runtime.py`: feed, price refresh, position workers, exit timer and restart reconciliation. Prepared buys and sells dispatch independently; global/per-mint entry gates remain only for legacy/reference brokers. Stale buys cancel. Pending exits block new entries in the same coin.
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

Latest continuation: [activation catch-up](../../docs/zeta/execution/ACTIVATION_CATCHUP_2026-10-05.md). 47 offline tests pass; one bounded production catch-up retrieved history, but deployed event decoding still prevents inference. Live remains disabled.

[Schema resolution](../../docs/zeta/execution/SUFFIX_RESOLUTION_2026-10-05.md): deployed creator-fee tail decoded, 50 tests and 281 production reserve checks pass. Latest probe still had an activation catch-up failure; no inference/trades.

Current: [complete paper path](../../docs/zeta/execution/PAPER_PATH_2026-10-05.md) verified on bounded production feed. 53 tests pass; real signing remains disabled pending order validation and limits.

Latest order checkpoint: [ORDERS_2026-10-05.md](../../docs/zeta/execution/ORDERS_2026-10-05.md). CLI defaults now use finite pilot caps (100 bps, 10,000 lamports fee, 5,000,000 setup); live signing remains disabled. Unsigned buy and atomic buy/sell production simulations passed; no real orders sent.

Latest lifecycle checkpoint: [LIFECYCLE_2026-10-05.md](../../docs/zeta/execution/LIFECYCLE_2026-10-05.md). 69 tests, five-minute cost-scenario paper run completed; both-side setup reservations enforced. `probe(300, costs=True)` opts into synthetic fee/deposit charges. Signing remains disabled.

User correction: speculative setup holds removed; 20,000-lamport round-trip network reservation only at entry, simulated setup allocated before sending. 70 tests pass. Older cost-probe results retain the prior reservation policy.

Latest: [FINAL_PAPER_2026-10-05.md](../../docs/zeta/execution/FINAL_PAPER_2026-10-05.md). `probe(300, costs=True, orders=True)` samples bounded unsigned buy builds beside paper fills. No signing or submission. Shared creator/holder fee reconstruction corrected and checked against confirmed history; 73 tests pass.

Latest: [BOUNDED_STOP_2026-10-05.md](../../docs/zeta/execution/BOUNDED_STOP_2026-10-05.md). `run` defaults to a persisted five-minute entry window, followed by continued exit/receipt management until drained; no automatic restart extension. 77 tests pass. Shared-fee repair now verified on fresh live transactions. Signing remains disabled.

User-operated launch: [OPERATOR_LAUNCH_2026-10-05.md](../../docs/zeta/execution/OPERATOR_LAUNCH_2026-10-05.md). `run --live-pilot --entry-seconds 300` enables the explicitly selected bounded pilot with automatic signing/submission. 81 tests pass; actual real fills remain unverified. This supersedes prior statements that every live launch is disabled.

Direct-builder verification and current limitations: `DIRECT_PUMPSWAP_2026-10-05.md`. Earlier Jupiter readiness notes below are historical.

Latest stale-data correction: chain-time mark freshness, independent held-pool exit feed, compact durable journal history, and measured paper build calibration. See the final section of HANDOFF_2026-10-05.md. Historical position readers must use ledger.load_state(db), not assume the operational snapshot contains completed positions. Offline-tested only; next run must verify chain-to-processing lag as well as trigger-to-fill latency.
