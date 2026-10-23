# Kill Trenches

> **Current ML direction (2026-09-02):** the supervised LightGBM probability
> heads and four-minute Entry Evaluation experiment are retired as the central
> trading approach. New agents must begin with
> [`RL_COIN_TRADING_DOSSIER_2026-09-02.md`](docs/RL_COIN_TRADING_DOSSIER_2026-09-02.md).
> Historical collection, decoding, storage, and audit code remains valid evidence;
> old supervised models and thresholds do not define the new policy.

An evidence-first Solana research system for studying Pump.fun launch behaviour. Collection is tiered to preserve the price/liquidity path and strategically useful transaction detail without paying to retain every repetitive program log.

The exhaustive research chronology, evidence, simulations, forward-test verdict, limitations and restart protocol are in [`STRATEGY1_RESEARCH_DOSSIER.md`](docs/STRATEGY1_RESEARCH_DOSSIER.md).

## Why Rust

Collection and decoding are latency-sensitive, long-running workloads, so the core is Rust. Offline clustering, statistical evaluation and strategy replay will use Python after the raw dataset is trustworthy.

## Current scope

- Free-compatible standard `logsSubscribe` mode for Pump.fun events
- Launch discovery using Pump's mint-authority PDA
- Exact per-mint bonding-curve state for ten minutes
- Full transaction detail for 15 seconds, or 45 seconds for generic non-Mayhem candidates
- A 30-second detail burst at 1.40x or curve completion
- Stable 2% full-detail control sample to measure information lost by the lean policy
- Optional `all_pump` scope for every bonding-curve transaction
- Developer+ `transactionSubscribe` mode for complete transaction metadata
- Durable SQLite storage in WAL mode
- Compressed raw transaction JSON during detailed windows
- Raw account bytes plus normalized reserves, supply and completion state throughout the price window
- Pump create, trade, completion and PumpSwap migration event decoding
- Normalized launch/trade lifecycle tables linked back to raw signatures
- Signature deduplication and automatic reconnect with backoff
- Bounded ingestion queue, so overload creates backpressure instead of silently losing data

The decoder is pinned to `pump-rust-client` 0.1.10, generated from Pump's published Anchor IDL. Unknown event discriminators are ignored; recognized malformed events are recorded as warnings. The collector intentionally does **not** classify wallets or label rugs yet. Those are derived claims and must remain reproducible from raw evidence.

## Streaming modes

`KT_STREAM_MODE=logs` is the default and works with a Helius Free key. It stores every standard Pump log notification and decodes the emitted on-chain events without issuing an HTTP request for every trade. This includes the signature, slot and event contents, but not full account lists or pre/post balances.

`KT_STREAM_MODE=transactions` uses Helius `transactionSubscribe`. It stores full transaction metadata and requires a plan that enables that method. The `payload_kind` column distinguishes the two sources permanently.

`KT_CAPTURE_SCOPE=launches_and_followup` first filters upstream for transactions containing Pump's mint-authority PDA, which is required by both `create` and `create_v2`. Each decoded mint gets a compact `accountSubscribe` on its bonding curve for `KT_PRICE_WATCH_SECONDS` (10 minutes by default). This records every curve-state change, so price, reserves, supply and completion remain reconstructable.

The costly per-mint transaction stream is bounded separately. Every launch gets `KT_DETAILED_WATCH_SECONDS` (15 seconds), generic non-Mayhem launches get `KT_CANDIDATE_DETAILED_WATCH_SECONDS` (45 seconds), and a deterministic `KT_CONTROL_SAMPLE_PERCENT` (2%) remains detailed for the full window. A mint gets a short `KT_PROMOTION_DETAIL_SECONDS` (30-second) detail burst if its curve price reaches `KT_PROMOTION_MULTIPLE_BPS` (1.40x by default) or completes. The control group is important: it lets us test whether the lean policy missed wallet behaviour instead of assuming it did not.

Use `launches` for creation transactions only, or `all_pump` when complete platform-wide bonding-curve flow is intentionally required. Recent unexpired launches are restored from SQLite after an application restart; active mint subscriptions are restored automatically after a WebSocket reconnect.

## Run

1. Create a Helius API key. A Free key works with the default `logs` mode.
2. Configure the collector:

   ```sh
   cp .env.example .env
   # Replace `replace-me` in .env with the API key.
   ```

3. Start collection:

   ```sh
   cargo run --release
   ```

4. Stop with `Ctrl-C`. The collector drains its queue and reports inserted and duplicate counts.

Raw records are written to `data/kill_trenches.sqlite`. API keys and collected data are excluded from git.

## Data schema

`raw_transactions` stores:

- transaction signature
- slot and transaction index
- local observation timestamp
- the complete Helius notification compressed with Zstandard
- capture scope used by the collector

`raw_transaction_targets` records whether each notification arrived through the launch-discovery filter, a dynamically watched mint, or a whole-program filter. This preserves provenance if one transaction matches multiple subscriptions.

`curve_snapshots` stores exact raw bonding-curve account bytes and normalized virtual/real reserves, total supply, completion status, creator, modes and quote mint. These updates are far smaller than transaction logs and preserve the full price/liquidity trajectory after detailed logging stops.

Normalized tables are written in the same SQLite transaction:

- `launches`: token identity, creator/user distinction, metadata, initial reserves and launch modes
- `trades`: ordered buys/sells, exact token/quote amounts, curve reserves and all reported fee components
- `trade_fee_shares`: creator-fee shareholder allocation reported by the event
- `completions`: bonding-curve completion events
- `migrations`: completed PumpSwap migrations and migration amounts
- `decode_warnings`: recognized data that could not be safely decoded

All on-chain `u64` amounts are stored as decimal text. This preserves exact values without risking SQLite's signed-integer limit; the analysis layer will cast them to an appropriate numeric type.

## Code organization

- `collector.rs`: WebSocket lifecycle and backpressure
- `decoder.rs`: Anchor event decoding and stable internal records
- `storage.rs`: schema and atomic persistence
- `model.rs`: raw transport model
- `config.rs`: environment configuration
- `analysis/`: leakage-safe feature extraction, wallet graphs, unsupervised
  clustering and chronological outcome evaluation

See `analysis/README.md` for the research workflow. Analysis remains separate
from collection so inference errors cannot corrupt source data.

## Latency-aware paper account

`kt-paper` is an isolated paper-trading process. It reads the main collector and
2CQ watcher databases, never requests a signing key, and never submits a Solana
transaction. Its own decisions and fills are written to `data/paper.sqlite`.

Install the analysis commands once:

```sh
./.venv/bin/pip install -e analysis
```

The current research arm is deliberately narrow:

1. Observe a 2CQ buy; never use the wallet label before that transaction arrives.
2. Wait until both the wallet buy is observable and the coin is at least five
   seconds old.
3. Require a non-2CQ trade in the preceding second, at least 3 SOL from at least
   three non-2CQ wallets during the first second, and more than 25% of 2CQ's
   original position still open.
4. Apply one second of entry latency.
5. Signal at +20%, -20%, or 30 seconds, then apply another second of exit latency.
6. Charge a conservative 6% variable round-trip cost. Stops fill at the delayed
   observed state, so a rug can gap through -20%.

Replay a synchronized captured run:

```sh
./.venv/bin/kt-paper replay \
  --main-db data/strategy1_10h_20260811T045152Z.sqlite \
  --watcher-db data/watcher_2cq_10h_20260811T045152Z.sqlite \
  --ledger-db data/paper_replay.sqlite \
  --start-ms 1786441517406 --end-ms 1786460029769 \
  --decision-seconds 5 --activity-lookback-seconds 1 \
  --entry-latency-seconds 1 --exit-latency-seconds 1 \
  --horizon-seconds 30 --take-profit 0.20 --stop-loss 0.20 \
  --stake-sol 0.01 --initial-balance-sol 1 \
  --round-trip-cost-bps 600 \
  --min-first-second-volume-sol 3 \
  --min-first-second-wallets 3 \
  --min-target-remaining-fraction 0.25
```

For a forward-only paper run, start the main collector and primary 2CQ watcher
first, then point `live` at their active databases:

```sh
./.venv/bin/kt-paper live \
  --main-db data/kill_trenches.sqlite \
  --watcher-db data/watcher.sqlite \
  --ledger-db data/paper.sqlite \
  --decision-seconds 5 --activity-lookback-seconds 1 \
  --entry-latency-seconds 1 --exit-latency-seconds 1 \
  --horizon-seconds 30 --take-profit 0.20 --stop-loss 0.20 \
  --stake-sol 0.01 --initial-balance-sol 1 \
  --round-trip-cost-bps 600 \
  --min-first-second-volume-sol 3 \
  --min-first-second-wallets 3 \
  --min-target-remaining-fraction 0.25 \
  --poll-ms 10 \
  --wake-addr 127.0.0.1:9471
```

The live process begins at invocation time and does not backfill old signals.
Stop it with `Ctrl-C`; accepted/rejected candidates and completed paper trades
remain in the ledger. This arm is a forward experiment, not an established edge.

The operational configuration uses `processed` observations for the fast path.
Every stored transaction and curve snapshot records its commitment provenance, so
processed data cannot be mistaken for confirmed history. The collectors send a
loopback-only wake-up after each SQLite commit; this carries no market data and
the paper process retains a 10 ms polling fallback if a wake-up is dropped. For
each accepted candidate only, the paper process asynchronously reconciles the
wallet signal through `getSignatureStatuses`; this never blocks the simulated
entry and avoids paying to duplicate the complete confirmed stream.

Inspect the most recent paper run at any time:

```sh
./.venv/bin/kt-paper report --ledger-db data/paper.sqlite
```
