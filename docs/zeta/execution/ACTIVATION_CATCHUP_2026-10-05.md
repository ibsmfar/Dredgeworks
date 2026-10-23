# Activation catch-up checkpoint

Supersedes the unimplemented catch-up status in TARGETED_STREAM_2026-10-05.md.
Live signing remains disabled. No real transaction was signed or submitted.

## Implemented and offline-tested

`activation.py` wraps the existing targeted socket. After the pool subscription
ACK it captures a processed upper slot, waits for that slot to confirm, and reads
successful, address-specific history from the graduation slot through that slot.
It follows pagination even when a nonempty page is shorter than the requested size.
The socket continues reading while history requests run. Merge requires the
migration and all buffered transactions at or below the upper slot to appear at
the same chain order in confirmed history. It sorts by (slot, transactionIndex)
and deduplicates signatures. Missing overlap, unavailable ordering, repeated
pagination, timeout, and resource-limit failures keep entries disabled.

Limits: 30 seconds including semaphore wait, four concurrent history readers,
four pages / 2,000 history rows / 32 MiB serialized history per activation;
32 pending activations and 32 MiB aggregate serialized live buffers, at most
2,000 buffered events per pool. Python object memory exceeds serialized size.
Overflow stops the feed and invalidates histories rather than silently dropping
transactions. There is no unbounded retry loop or whole-program fallback.

Runtime builds each pool's feature history separately and commits it only on
successful complete replay. Historical rows do not produce predictions or buys,
and their marks cannot fill paper orders. Live duplicate deliveries are suppressed
per signature AND pool so a multi-pool transaction cannot suppress another watch.
Restarted positions still receive exit-only watches; general reconnect backfill
and multi-socket capacity scaling are not implemented.

47 tests pass, including catch-up pagination, missing/changed overlap, ordering,
deduplication, concurrent receive, cancellation, timeout, buffer overflow, atomic
schema-error rejection, no historical orders, first subsequent live signal, and
two-pool delivery. Existing frozen feature/prediction checks remain passing.

## Production observation, not full execution validation

Evidence: `evidence/paper_20261005T185314Z/`. Probe ran 60.004 seconds starting
2026-10-05T18:53:15Z and stopped normally. One SOL graduation, one acknowledged
pool subscription, one completed catch-up with six merged transactions, overlap
check passed. Runtime rejected that history because deployed swap events still
fail strict schema decoding. Coin remained ineligible. Zero predictions, paper
positions, signed transactions or submitted transactions.

975 pool notifications; 24,286,450 WebSocket text bytes; peak activation buffer
113,546 serialized bytes; process peak RSS 102,629,376 bytes. These traffic counts
exclude HTTP history/price traffic and do not predict monthly consumption.
Subscription request-to-ACK was 41.8 ms; this is not trade latency. Runtime
recorded 775 decoder errors outside the failed isolated replay. No inference
latency claim is possible. The probe verified transport catch-up for one example,
not all graduations, twelve-hour completeness or production feature parity.

`final_checks.json` confirms source hashes match the probe, 47 passing tests,
and unchanged model/funding hashes. Existing artifacts and unrelated processes
were not modified by this work.

## Remaining blocker and next work

Re-fetched the [official PumpSwap IDL](https://raw.githubusercontent.com/pump-fun/pump-public-docs/main/idl/pump_amm.json):
SHA256 `2091433899b07d003d98118ae6cd3c628960fd393b40710b6e15bce6d0e7f2d1`.
BuyEvent and SellEvent still end at holder_rewards_bps / holder_rewards, with no
definition for the observed additional eight bytes. This does not resolve deployed
semantics. Strict rejection remains; no truncation or invented zero values.

Obtain and verify deployed event semantics, including quote/reserve effects, then
repeat a bounded graduation-to-inference paper check. Quote-to-instruction/account
binding remains unvalidated; no direct PumpSwap order builder was added in this
checkpoint. Finite execution limits are also unresolved. Do not enable signing.
