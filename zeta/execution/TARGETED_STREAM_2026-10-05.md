# Targeted graduation and pool subscriptions

Implemented October 5 after reviewing the prior Strategy 4/RL collector.
No full-program subscription is used by Runtime, paper_probe, or schema_probe.
Live execution remains disabled. No trades signed or submitted.

## Implemented

`transport.targeted_stream` uses one Enhanced WebSocket connection:

- Discovery: successful transactions requiring BOTH the Pump and PumpSwap program
  accounts. Decode CompletePumpAmmMigrationEvent; ignore other matching activity.
- Pool tracking: add a separate accountInclude subscription for each discovered
  pool, immediately after registration, before reading another notification.
- Expiry: unsubscribe when the runtime removes the twelve-hour watch. Owned lots
  retain an exit-only pool watch; pool identity is now journaled with new lots and
  restored for exits after process restart. Incomplete feature histories never
  re-enable entries on restart.
- Validate subscription acknowledgements, reject provider errors, discard late
  notifications after unsubscribe, and measure bytes/activation latency. A
  conservative 900-pool per-connection cap fails explicitly rather than silently
  dropping watches; multi-connection sharding is not implemented or verified.
- Flag each new pool's activation history as incomplete. A subscription ACK does
  not clear this flag. No model signal may open a lot until history catch-up is
  implemented and verified. Unknown event schemas remain a separate entry blocker.

This is the primary-pool observation scope of the frozen model. It is not a claim
of all-venue/wallet-transfer coverage. Non-SOL graduations can be observed but are
not admitted to the frozen SOL model.

## Production check

Bounded paper check: 60.002 seconds, October 5 at 13:44:57 America/Chicago.
Evidence: `evidence/paper_20261005T184456Z/`.

| Observation | Count/value |
|---|---:|
| Discovery subscription ACK | 1 |
| Graduation events | 2 SOL pools |
| Pool subscription ACKs | 2 |
| Discovery notifications (before event filtering) | 68 |
| Actual migration notifications | 2 |
| Pool notifications | 784 |
| Transactions delivered to runtime | 786 |
| Received WebSocket text bytes | 17,018,008 |
| Maximum pool subscription request-to-ACK time | 53.06 ms |
| Tracked transaction decoder failures | 783 |
| Predictions / orders / fills | 0 / 0 / 0 |

This verifies a real migration-to-targeted-subscription path. It does not verify
inference, fills, twelve-hour live expiry, max-pool capacity, or reconnect recovery.
The 53 ms excludes discovery lag and is not transaction execution latency. Traffic
is lower than the earlier broad probe, but the windows and watched populations
are different, so this is not a controlled bandwidth ratio or monthly forecast.

## Confirmed activation gap

For the first pool, queried successful confirmed history for its graduation slot
453663324 through the first streamed pool notification's slot (also 453663324).
Pagination completed in two requests. Four transactions were returned: migration,
two intervening transactions, and the first streamed pool transaction. All had
transactionIndex. Evidence: `activation_audit_complete.json`; the earlier one-page
partial audit is preserved separately.

Thus subscribing quickly is not enough: two transactions preceded the first pool
notification in this actual sample. The next implementation must subscribe first,
recover the bounded initial interval while buffering live notifications, merge by
signature and chain order, and replay history without placing retroactive orders.
This catch-up is NOT implemented yet. Do not clear activation_gap on ACK or assume
an empty/missing page proves inactivity. The deployed swap suffix remains unresolved,
so catch-up data cannot yet be promoted into a verified feature history anyway.

## Offline verification and sources

38 tests pass. New coverage checks targeted request filters, dynamic pool addition,
ACK handling, unsubscribe/expiry, sanitized errors, activation entry fencing, and
restart exit watches. Existing frozen feature/prediction fixtures still pass.
After the measured run, error handling was adjusted to retain activation flags
also when initial transaction decoding fails; that final adjustment is offline-tested.

- Historical live implementation: `src/bin/strategy4_live_paper/graduations.rs`.
- Historical address-specific discovery: `ml_pipeline/backfill_daily.py` and
  `ml_pipeline/probe_pump_migrations_helius.py` (migration account 39azUY...UJjg).
- [Helius transactionSubscribe filters](https://www.helius.dev/docs/rpc/websocket/transaction-subscribe).
- [Helius slot-bounded transaction history](https://www.helius.dev/docs/rpc/gettransactionsforaddress).

No user decision is needed for these plumbing fixes. Explicit slippage/fee/setup
limits and validated swap construction remain prerequisites to a real trade.
