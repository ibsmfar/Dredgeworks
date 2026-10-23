# Live stream admission audit — 2026-09-04

## Decision

Keep passive collection running. Do not train on current `pool-state-v2`
recordings: `collector_db.materialize_campaign` now rejects them. No trading or
optimizer service was started. Historical reconstruction continues separately.

`pool-state-v3-causal-stream` is a RESERVED admission contract, not a deployed
implementation. Do not change the collector run version merely to bypass this
guard. The candidate producer now writes `pool-state-v3-capture-unverified`,
which is also blocked. This is an audit boundary, not training permission.

## Confirmed problems

1. `helius-laserstream 0.6.3/src/client.rs` reconnects silently on transient errors
   and defaults to replaying from its tracked slot. The consumer error branch
   therefore does not announce every reconnect. Slot arrival alone does not
   prove recovery is current.
2. `graduations.rs` previously deduplicated events only within a transaction,
   not across replayed messages. SQLite ignores duplicate signatures, while the
   in-memory watch appends them and can inflate the volume gate. A bounded
   100,000-event cache now deduplicates by signature plus event identity. Tested,
   NOT deployed; gaps exceeding its retention remain unresolved.
3. The main collector awaits supply, Jupiter, pool-discovery and initial bundle
   calls in its event loop. Events accumulate in an unbounded channel. On
   consumption their timestamps are overwritten with the current time. A queued
   slot also advances the heartbeat to consumption time. Older activity can
   therefore appear as a later burst; replay/backlog can appear fresh.
4. `activate` awaits the fingerprint lookup, then `storage.open_campaign` records
   its initial bundle at `gate.at`, not actual availability time. Later balances
   may reach earlier frames. Existing timing provenance cannot prove causality.

## Required fixes before v3 admission

- Consume/persist stream events independently of slow network calls. Preserve
  source slot, receipt time and persistence time; never retime a backlog into a
  fabricated current burst.
- Detect hidden reconnect gaps, stale replay and consumer backlog. Stop causal
  watermarks while incomplete. Reconcile a provably complete replay or invalidate
  the campaign; never interpret a data gap as market inactivity.
- Bound queues and dedup storage; fail closed on overflow. Duplicate graduations
  must not reset watch history or extend lifetime.
- Capture qualifying campaigns immediately without blocking ingestion. Timestamp
  bundle results when available. If policy decisions wait, store an explicit
  delayed policy start and keep earlier observations as context. No backdating or
  fabricated known-zero bundle.
- Retirement must use persisted stream progress, not wall time alone. Test
  silence, reconnect, duplicate slots/signatures, slow API calls, clock skew and
  queue overflow. Then controlled restart, preserving old records and explicitly
  invalidating interrupted episodes. Audit one completed new campaign end-to-end.
- No retrospective v3 relabeling. No live model admission until these checks pass.

## Other safeguards implemented

Corpus audit resolves repair attempts per mint using the longest requested
horizon (latest report breaks ties), retains provenance and flags a previously
terminal case that regresses. An extension is no longer counted as another coin.

Trajectory writes now take a file lock and reject changed content under an
existing campaign ID. Identical rebuilds are idempotent. Unindexed orphan shards
require explicit recovery. A changed admitted trajectory needs a new corpus.
Already-running materializers retain their imported code; later children import
the new writer. The queue's current code-input list does not yet include
`trajectory.py`; expand/freeze that dependency list at the next safe restart.

## Corpus state at this audit

August 24: 284 terminal trajectories of 345 candidates; 60 incomplete cases are
fetching market/bundle history through three hours, one never requalified.
August 23: 85 terminal trajectories of 133 candidates. August 22 is processing.
Three hours is a fetch boundary, never a forced terminal. Extend active cases.
Recent-day exact fetches continue. Re-read status files for current counts.

The 60-case bundle extension finished with exit 0 and no failures. Its completion
marker is `data/rl_coin_agent_v3/historical/extension_3h_2026-08-24.bundle-complete.json`.
The separate `extension_materialization_queue.json` supervisor waits for the
verified external extension archive manifest, then builds the three-hour repair
report automatically. Status: `data/rl_coin_agent_v3/historical/extension_queue/status.json`.
This queue pins the trajectory writer dependency too. Do not launch a duplicate.

Latest structural audit covered 369 unique terminal coins and 610,005 recorded
seconds, with no errors or missing/unreported shards at that snapshot. It does
not certify the remaining unprocessed coins or authorize training by itself.

These are structural and software checks, not market training or trading edge.
Final chronological evaluation remains unauthorized and untouched by this work.

## Continuation implementation (not yet deployed to the running collector)

- Jupiter polling, supply resolution, pool discovery and initial bundle lookup
  now run in background tasks. Radar is single-flight; supply/pool lookups are
  bounded to 16 pending requests. Failed supplies retry rather than assuming
  one billion tokens. A pending supply cannot satisfy the market-cap gate.
- Campaign recording opens immediately with an explicit database-only pending
  bundle marker. No bundle snapshot exists until the result arrives. The new
  `bundle_available_at` column stores its actual availability. Initial bundle
  metadata is immutable; later snapshots cannot rewrite the initial state.
- Bundle refreshes are single-flight per active campaign. The model adapter
  still rejects a bundle first available after activation: explicit delayed
  policy readiness remains to implement; do not bypass this rejection.
- Receipt timestamps are no longer overwritten on consumption. Heartbeats carry
  producer receipt and source creation timestamps. The stream queue is bounded;
  overflow closes it instead of silently dropping events. A three-second
  inter-arrival stall signals unverified continuity (the pinned SDK reconnect
  loop always waits five seconds). Startup without any received message is not
  counted as a reconnect gap.
- The live policy path now has its own legacy-version admission guard. Its
  incremental pool-state handling matches historical materialization through
  a partial first second and a swap followed by a liquidity drain. Tests pass.
- Retirement now checks persisted stream progress rather than advancing purely
  on wall time, skips a pool state newer than that watermark, and recognizes a
  drained pool as zero market cap. Five-minute flow selection has an explicit
  upper timestamp bound; the watch retains six minutes for watermark headroom.

### Probe evidence and unresolved timing

The initial debug probe rejected a source timestamp aged 3.081 seconds. Confirmed
messages can legitimately be older than three seconds, so source timestamp age
and local inter-arrival continuity must not be conflated. The source-age guard
is currently a provisional 30-second stale-replay ceiling, NOT an execution-delay
assumption or a validated freshness guarantee.

A 40-second DEBUG probe then saw 16 heartbeats, zero gaps, zero consumer-queue
lag, but source ages of 6.114–29.471 seconds (median 16.145 seconds). This is NOT
sufficient evidence to deploy. An optimized release probe is being compared;
`RL_STREAM_PROBE_SECONDS=40` performs no campaign writes or trades and now prints
source/receipt/slot samples. Determine whether delay is debug decoding backlog,
provider backlog, or timestamp semantics before accepting these records.

The running service remains the earlier PID 15509 at this checkpoint. A release
candidate was compiled at `target/release/rl_live_collector`; an unexpected
service restart would pick it up. No explicit restart was issued. Both old and
candidate capture versions remain blocked from training. Before future builds,
preserve the deployed executable separately so build output cannot change the
restart target implicitly.

### Historical progress and identity repair

August 22 added 84 terminal trajectories: 453 published terminal coins across
August 22–24. Extension materialization is already adding further shards; until
its report is committed an audit may correctly report those as unreported.
Do not treat a partial report as completed admission.

August 21 failed because archived window 419699 belonged to a coin whose current
graduation date changed to August 26. It is not a selected training candidate.
The window itself, policy, mint and pool still exist. The loader now resolves
such IDs directly and checks policy identity instead of depending on a mutable
graduation-date filter. Its regression test passes. No dates were rewritten.
All 2,677 old repair candidates and 345 August 24 candidates were compared with
current mint metadata: zero pool/date differences in those selected manifests.

The failed August 21 job is retrying independently under
`data/rl_coin_agent_v3/historical/archive_identity_retry_queue/status.json`.
The main queue continues other dates and still remembers that earlier failure;
reconcile its completion ledger after the retry succeeds, without duplicating
an active materializer. The 60-case three-hour extension fetch finished with
113 verified windows, 246,083 transactions and 126,950 reported RPC credits.

## Network saturation isolated at 20:51 UTC; capture deployment at 20:57 UTC

These measurements supersede the earlier tentative decoding-backlog diagnosis.
All probes were read-only and lasted 40 seconds. No policy ran.

| Control | Pools | Heartbeats | Market events | Source-age median/max | Gaps |
|---|---:|---:|---:|---:|---:|
| Narrow migration filter, no watched pools | 0 | 122 | 0 | 896/4173 ms | 0 |
| Same filter plus existing watched pools | 116 | 11 | 142 | 9679/26332 ms | 2 |
| Watched pools, application decoding disabled | 115 | 4 | 0 | 13135/14800 ms | 2 |
| Alternative Pittsburgh endpoint, downloads running | 115 | 64 | 370 | 5630/12270 ms | 0 |
| Newark, historical downloads temporarily paused | 116 | 120 | 992 | -130/33 ms | 0 |
| Newark, gzip downloads resumed at eight workers per major job | 134 | 123 | 1187 | 54/758 ms | 0 |

Small negative source ages reflect cross-host clock offset, not negative physical
latency. Consumer queue lag was zero in the loaded/paused comparisons. The
paused-download wrapper resumed every stopped process in a finally block.
The interface was receiving roughly 25 MB/s before the change. Thus shared-link
saturation is supported by an intervention, not guessed from losing trades.

`RpcClient` now requests gzip and decodes it before JSON parsing. A real Helius
signature-page test returned 72,305 compressed bytes for 231,448 decoded bytes;
result semantics are unchanged. Ten RPC/backfill tests passed, including gzip,
identity, corrupt compression and compressed errors. The old-day fetch resumed
at August 10 with eight workers; the recent-day queue resumed September 2 with
eight workers, reusing committed pages. No credit cap was introduced. The
12-hour extension fetch continues separately; further network pressure must be
handled rather than loosening causal admission safeguards.

The migration filter also now requires BOTH Pump and PumpSwap program accounts,
not all Pump bonding-curve traffic. Pump's installed migrate IDL requires the
PumpSwap account, and three real archived migration transactions were checked.
The [official transaction-filter semantics](https://www.helius.dev/docs/laserstream/grpc)
specify AND between fields and OR within account_include. The
[delivery guarantees](https://www.helius.dev/docs/laserstream/delivery-guarantees)
describe ordered confirmed delivery; source age still must be measured locally.

Eight collector unit tests and 56 Python RL tests passed. The first Python test
attempt used .venv-ml (no torch); the successful full run used .venv-rl. The shared
S4 binary's 60 tests also passed. These are software checks, not learned edge.

The installed capture executable is pinned separately from cargo build output:
`target/rl-deployed/rl_live_collector-capture-v3-20260904`, SHA256
`e7472390a2d17ed50589bb378ba7d99a4ab796dfb00652db32cd00b844de9bc6`.
The launch script now uses this exact path. PID 15509 received a graceful TERM
for the controlled restart. Check the newest rl_runs row for actual start time.
Prior active episodes remain preserved and are invalidated as interrupted;
neither their data nor weights are silently reused.

The new capture version adds rl_stream_progress and rl_event_timing with source,
receipt and persistence timestamps, plus transaction index. Bundle availability,
bounded ingestion, nonblocking lookups and source-aware watermarks are included.
The reserved model-ready version is still NOT enabled. Delayed policy readiness,
full campaign timing verification and historical/live parity remain required.

The three-hour extension committed 39 additional terminal coins; 21 still-active
cases are now fetching through twelve hours. Its bundle backfill completed with
zero failures. The archive-after-fetch wrapper and extension12h_queue wait for
verified commits before materialization. August 21 retry completed: 115 terminal
of 177 candidates. August 20 added 104 of 156. There are 711 reported terminal
coins before the next day commits. All 3,022 frozen candidate identities were
also checked against every enrichment-window pool: zero mismatched pools.

## Ordering metadata repair and current continuation — 21:07 UTC

**Do not train v3 yet.** `market/TRAINING_BLOCKED.json` is enforced by both the
recurrent Q and PPO partition loaders. Structural validity is not causal
admission. The last completed audit had 711 trajectories, 1,187,968 seconds,
zero structural errors, no missing or unreported shards. It predates this hold.

A 25,000-transaction SQLite metadata sample over the first 25 August 24
candidates contained 7,413 default -1 transaction indices. In ten examined raw
payloads for the first candidate the true indices were present (e.g. 2050, 2051,
1119). The database decoder incorrectly used the legacy metadata field rather
than the raw source. This can change same-slot ordering, final per-second
reserves, activation and labels. Do not guess the number of affected campaigns.

`transaction_order_index` now prefers raw transactionIndex, falls back only to
a known database index, and rejects conflicting known values. Multiple distinct
transactions in one slot must have verified distinct indices. No alphabetical
signature ordering may invent an unknown sequence. Fresh extension archive
sampling found 819 transactions with zero missing raw indices. This is a sample,
not certification of every older archive.

The independent August 24 original-hour rebuild is running under
`historical/order_audit_queue/status.json`, output `order_audit_market`, report
`historical/order_audit/2026-08-24.json`. Compare each rebuilt trajectory and
status with the original; then audit/rebuild August 24 extensions as needed and
construct a clearly versioned corrected corpus. Preserve old shards; their
immutable writer intentionally refuses changed content under the same ID.
No model was trained from the affected corpus. Archive-only old-day jobs do not
use that defective SQLite index field, but new jobs now also validate order.

The Python 3.10 timestamp adapter was also updated to accept nine-digit provider
timestamps by truncating sub-microseconds, never rounding across a millisecond.
Tests include UTC, EDT offsets and the last nanosecond of a second.

Capture run 14 began 20:57:04 UTC; PID 42002 uses the pinned executable. Its first
1,029 persisted slots had source-age median -143 ms, maximum 1,249 ms and
persistence lag at most 2 ms. The small negative age is clock offset. No new
campaign had activated at 21:02; the continuous stream was current. Previous
run 13 is stopped with five retired and six invalid/interrupted records preserved.

Additional running repair stages:
- `historical/old_extensions/status.json`: eight-worker gzip repair of unresolved
  August 23, 22, 21 and 20 cases through twelve hours, sequential per-day bundle,
  fetch, verified archive, materialization. No hand-picked outcomes.
- August 24 twelve-hour fetch PID 38375; its archive wrapper waits for that
  process to exit and independently verifies every window before copying.
  `extension12h_queue` waits for the verified external manifest and bundle marker.
- Main materialization queue continues August 19 and earlier. August 21 was
  successfully recovered by the independent retry; the original parent's old
  failure ledger still needs reconciliation at its safe completion boundary.
- Recent enrichment supervisor PID 40784 resumes September 2 with eight workers;
  old repair loop resumes August 10 and earlier at eight workers. Neither has
  a credit cap. Do not revive the former uncompressed 48-worker processes.

The main queue's startup-only code fingerprint does not capture later child
imports after source edits. Do not use it as proof of uniform materializer code.
The final corpus needs its own explicit construction provenance and audit.
Keep the existing five-minute watch-rl-corpus-build heartbeat; do not duplicate it.

## Continuation checkpoint — 21:13 UTC

All 60 RL tests and four compressed-RPC tests pass. Newly started materializer
children now print and persist `transaction_order_contract` and
`source_sha256_at_import`. Already-running children will not acquire these
fields retroactively. Missing provenance must not be filled in from today's
source hash. The ordering-rebuild child 44221 is still running, past 150 of 345
database-context decodes; it started with the corrected ordering implementation
but before the new provenance fields were added. Training hold remains.

August 19 finished with 99 terminal cases, bringing reported terminal cases to
810 before further extensions. This is a reconstruction count, not training
admission. Main queue is processing August 18. The August 24 twelve-hour archive
is complete and verified; child 43897 is materializing it. That child predates
the ordering fix and its output requires review/rebuild, not automatic admission.

Run 14 has one active graduate-stream campaign:
`AakXjyF6nSmFw2MKfuBR871cVWU9AQU5xA2fXErmpump`, activated at
21:03:04.216516 UTC, initial bundle available at 21:03:04.770073 UTC.
The last 500 progress records at this check had median source age -90 ms,
maximum 265 ms, and maximum persistence lag 49 ms; newest progress was 0.29 s
old. Negative age reflects clock offset. Capture remains timely under concurrent
downloads, but still uses the explicitly unverified capture version: no live
policy or optimizer was started. Delayed bundle availability and subscription
readiness must remain explicit before live training admission.

## Superseding priority — 21:26 UTC

Read [VIRTUAL_RESERVE_REPAIR_2026-09-04.md](VIRTUAL_RESERVE_REPAIR_2026-09-04.md)
before resuming any historical materializer. Actual archived trades prove that
physical-only reserves understate the curve price in sampled boosted pools.
The four materialization supervisors and children are intentionally stopped;
raw downloads and live passive recording continue. The current materializer CLI
fails closed until the real/effective reserve distinction is implemented and
verified. The ordering-only rebuild does not resolve this additional defect.
Do not report old structural passes or the 810 terminal count as training-ready.
