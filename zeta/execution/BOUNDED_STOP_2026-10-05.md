# Bounded stop and final reserve check — October 5

Implemented in Runtime.run(entry_seconds=300), exposed as CLI --entry-seconds (maximum 300 seconds). The entry deadline is persisted in the ledger. Restart preserves it; it never creates another entry window automatically. Deadline checks reject new signals and queued/stale buys. After the window, the runtime keeps the feed, price updates, exit timers and receipt workers running. Drain completes only when no managed positions and no unresolved attempts remain. Orphaned unsent buy reservations are canceled; uncertain transactions are reconciled, not assumed failed. A fatal worker/journal error disables entries and terminates workers without claiming a clean drain. Existing position records remain for recovery.

There is deliberately no wall-clock hard kill for the exit phase: a failed sell or unknown receipt can take longer than the five-minute entry window. Shutdown after full reconciliation is distinct from a manual/process failure. Existing +20%/-10%/300-second exits are unchanged; the entry cutoff does not force early sales.

77 tests pass. Added tests cover expired-window signal rejection, queued buy cancellation, continued inventory management until timeout, unknown outcomes preventing clean stop, and deadline persistence across restart. These lifecycle tests use synthetic/paper execution, not actual submitted orders.

## Fresh production reserve verification

`evidence/reserve_live_20261005T200146Z/result.json`: 60.003 seconds, one explicitly targeted pool, 418 transactions, 416 physical reserve checks, twenty shared creator/holder fee cases, zero errors. Received 10,332,013 bytes JSON text. Fresh processed feed, no retrospective model signals, no model inference, no private key loading. Up to three public samples preserved. This directly exercises the previous fee double-count fix on a new live stream.

## Current unsigned buy/sell verification

`evidence/bounded_stop_20261005/unsigned_roundtrip_simulation.json`: current unsigned atomic buy then sell succeeded, 229,011 compute units, 706 bytes. Input 4,158,349 lamports; sell input 79,914,300,341 raw token units supplied by the simulated buy. This is an atomic simulation, not two separately landed trades. No wallet key loaded, no signing or submission.

## Status

Pre-trade software work in this checkpoint is complete. Frozen model/cutoff and fixed funding budgets unchanged; unrelated processes untouched. Test/probe processes ended. Real separate buy/sell landing, receipt/restart behavior against a traded wallet, and realized slippage remain unmeasured. Continuous twelve-hour/reconnect coverage also remains outside these bounded checks. live_enabled stays false; no claim of production-live trading readiness or executable profitability.
