# Execution validation — October 5, 2026

Live execution remains disabled. No private wallet key was loaded by the probes;
no transaction was signed or submitted. Funding and the frozen model are unchanged.

## Current outcome

The five-minute production-feed paper probe completed, but graduation-to-inference
validation failed because deployed PumpSwap swap events exceed the published schema.
This is not a profitable or unprofitable trading result: there were no predictions,
accepted entries, paper fills, or real fills.

Evidence: `evidence/paper_20261005T161142Z/result.json`, `public_samples.json`,
`rpc_verification.json`, `source_hashes.json`, and its separate `paper.sqlite`.
The run was October 5, 11:11:42–11:16:42 America/Chicago (16:11:42–16:16:42 UTC).

| Measured item | Result |
|---|---:|
| Wall duration | 300.044 seconds |
| Transaction notifications | 157,758 |
| Notifications with chain transactionIndex | 157,758 |
| Duplicate signatures ignored | 41 |
| Graduations observed | 3: 2 SOL, 1 USDC |
| Transactions touching registered pools | 18,097 |
| Tracked transaction decoding failures | 4,396 |
| Model predictions / entries / fills | 0 / 0 / 0 |
| Received UTF-8 WebSocket text | 3,289,726,406 bytes |
| Average notification rate | approximately 526/second |
| Event-loop scheduling lag p99 / max | 1.48 / 1.90 ms |
| Peak process RSS | 115,720,192 bytes |
| Protected / trading / fee allowance | 125,751,660 / 83,834,439 / 41,917,220 lamports |

These are notification counts, not economic swap counts. Watched transactions
include non-swap activity. Text bytes are application payload measurements, not a
provider billing receipt. The last-10,000 processing-time distribution mostly
measures filtering; it is not inference or trade latency. Block timestamps were
absent, so chain-to-client latency was not measured. No reconnect occurred in the
completed run. Neither a twelve-hour live lifetime nor recovery across an actual
provider disconnect was verified in this five-minute sample.

## Concrete corrections

- Fixed CompletePumpAmmMigrationEvent layout: 168 bytes for the original event,
  200 with quote_mint, including discriminator. Timestamp at offset 128, pool at
  136, appended quote at 168. Previous code incorrectly expected 192/224 and read
  timestamp/pool at 152/160. Official IDL plus a confirmed mainnet fixture now
  support this correction. Native-SOL sentinel is normalized to WSOL.
- Register all decoded graduations, including non-SOL metadata. The frozen model
  admits only eligible SOL pools; converting USDC pools would be a model-contract
  change, not an implicit implementation detail.
- Skip unwatched pool traffic before decoding PumpSwap events. A tracked decoding
  failure disables the affected coins, without reconnecting and discarding every
  other coin's history. Unknown suffixes still fail; they are not truncated.
- Use actual transactionIndex for coin order. Missing/reversed order disables
  that coin instead of fabricating chain order from receipt sequence. Receiving
  an index does not prove provider delivery is complete or globally ordered.
- Expire histories after twelve hours while retaining pool/mark tracking for owned
  lots until their exits resolve. No new entries beyond the twelve-hour boundary.
- Preserve feature history during stale pricing, but block new entries until FX
  freshness returns. Duplicate graduation records do not re-enable invalid history.
- Exposed the existing runtime event-processing path for the paper probe, avoiding
  a separate simulated strategy implementation. Added bounded counters and timing.
- After the measured run, tightened paper fills to refuse stale marks; timeout
  still triggers, but unresolved exit inventory remains owned. Also optimized
  watched-account lookup. These final changes have offline verification only.

34 tests pass, including the existing 300 synthetic feature-reference transactions
and 1,000 frozen prediction fixtures. New tests cover real graduation bytes,
migration plus multiple swaps in one transaction, error isolation, duplicate and
missing/reversed ordering, SOL normalization, unsupported quotes, twelve-hour
expiry, repeated independent lots, stale FX, and unresolved stale-mark exits.
These tests do not clear production readiness.

An initial 117-second diagnostic was stopped after discovering the migration bug.
Its evidence is preserved in `evidence/paper_20261005T160920Z`; it received 54,178
notifications and 1,135,109,542 text bytes, with three unscoped data errors and no
registered coins. It must not be merged into the corrected five-minute results.

## What the schema investigation established

The saved migration transaction decodes successfully. Its CreatePoolEvent is 344
bytes and InitBoostEvent 136 bytes. The next two sampled transactions each contain
a 504-byte BuyEvent, eight bytes beyond the currently published layout. All three
saved transactions were retrieved independently through confirmed RPC: their
PumpSwap CPI bytes match the WebSocket copies. This is not merely a WSS formatting
problem. Earlier evidence also contains 441-byte SellEvents with an extra eight bytes.

Official GitHub IDL, official SDK 1.20.0, and the on-chain legacy Anchor IDL were
checked. The SDK is behind GitHub; the on-chain IDL is older still. None supplies
a verified definition for the suffix. No unknown bytes were assigned speculative
names or used to manufacture zero activity. Small schema evidence is under
`evidence/20261005_validation/`, including the RPC IDL account hash and context slot.

## Discovery and concurrency decision

The repository already implements two useful patterns:

1. `src/collector.rs`: standard logsSubscribe, with separate full transaction work.
2. `src/bin/strategy4_live_paper/graduations.rs`: LaserStream migration filter
   requiring Pump and PumpSwap, plus a watchlist of graduated pools. This is
   historical infrastructure, not a process restarted by this task.

Enhanced WSS transactionSubscribe provides full processed transactions and
transactionIndex. The diagnostic uses one shared PumpSwap/migration subscription,
so migration and immediate pool transactions are already covered. Coin histories
are ordinary keyed state, not one thread/socket per coin. The shared feed includes
successful PumpSwap transactions, not all venues, arbitrary wallet transfers, or
failed transactions. The frozen model consumes completed relevant swap transactions.

The full-program feed is too broad to adopt for continuous operation without a
bandwidth decision. At the observed rate it would be roughly 28.4 TB per 30 days
if sustained; that is an extrapolation, not a forecast. Helius currently publishes
20 credits/MB, implying roughly 65,795 credits for this run's text bytes if that
metering basis applies; actual billed usage was not queried. A targeted graduation
plus pool-watch stream is the next practical transport improvement. It must cover
the subscription activation gap and reconnects rather than silently losing the
first trades. Do not add hundreds of OS threads or purchase a new plan by default.

Sources checked October 5:
- [Pump migration IDL](https://github.com/pump-fun/pump-public-docs/blob/main/idl/pump.json)
- [PumpSwap IDL](https://github.com/pump-fun/pump-public-docs/blob/main/idl/pump_amm.json)
- [Helius transactionSubscribe](https://www.helius.dev/docs/rpc/websocket/transaction-subscribe)
- [Helius streaming access and metering](https://www.helius.dev/blog/laserstream-websockets)

## Next bounded work

Resolve deployed swap schema semantics before admitting market history. Then prove
real graduation-to-feature/inference behavior and narrower subscription coverage.
Direct PumpSwap execution remains a candidate; no direct builder was added and
Jupiter instruction validation remains unfinished. Preserve the existing broker
until a replacement is independently checked. Explicit slippage, fee and setup
limits still need resolution before any real-money attempt.

Run the bounded diagnostic with `zeta/.venv/bin/python -m zeta.execution probe`.
It is always paper-only and rejects --live. It reads the existing fixed funding
snapshot and uses a fresh isolated evidence directory, never resetting live funds.
Do not rerun the broad feed merely to obtain more examples of the known mismatch.
