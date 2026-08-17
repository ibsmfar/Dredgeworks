# Strategy 4 Helius-event live paper trader

This binary observes Jupiter for discovery and paper-trades only. It contains no
transaction sender and cannot place a real trade.

## Pipeline

1. Pulse Jupiter `toptrending/5m` every 30 seconds.
2. Count a pulse only when five-minute buy volume exceeds the dynamic floor, buy
   share is at least 55%, and the buy counter or buy volume has advanced.
3. Promote after four consecutive qualifying pulses: approximately two minutes of
   sustained activity. Maintain at most eight candidates/positions at once.
4. Resolve the candidate's highest-volume PumpSwap or Raydium pool once, subscribe
   only to its relevant vault through Helius, and remove Jupiter from the candidate
   decision path. Raydium CLMM also gets one pool-state subscription for exact price.
5. Derive every subsequent price and buy/sell event locally. PumpSwap, Raydium AMM
   v4, and Raydium CPMM use vault/reserve movement; Raydium CLMM uses vault flow plus
   its on-chain square-root price. Unsupported pool types are recorded and released.
6. Evaluate one paper configuration against one shared event tape. Alternative rules
   are tested offline from the stored metrics instead of duplicating live workers.

## Discovery and entry

- Four consecutive volume-qualified discovery pulses.
- No market-cap floor.
- Discovery buy share: at least 55%.
- Dynamic buy-volume floor:
  `max($5,000, min(5% of liquidity, $20,000))`.
- After promotion, 45 seconds of exact Helius flow.
- Exact buy share: at least 50%.
- Buys in at least three 15-second buckets.
- Largest buy at most 40% of rolling buys.
- Locally derived price advances at least 2% and is no more than 30% above its
  confirmation-window low.
- Candidate timeout: five minutes.

## Exit

- Five-minute buy exhaustion: rolling buy volume falls to 70% or less of its peak
  while buy share is 50% or lower.
- Fast negative catalyst: completed 30-second flow is at least 53% sells, net selling
  exceeds both $2,000 and 5% of scaled liquidity, spans two five-second buckets, and
  persists for three completed seconds.
- Price declines alone do not close a profitable trade; they are context for the
  volume/flow invalidation rules.
- Maximum hold: three hours.
- Paper fills: 50 bps entry slippage, 50 bps exit slippage, and 30 bps round-trip fees.

## Deferred: exceptional multi-leg runners

The TOAD replay (`A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump`, August 8,
2026) entered near $216K market cap and exited near $1.88M for approximately
+766.5% net. It later continued toward $18M, but launches with that many distinct
legs are exceptionally rare. Strategy 4 should currently optimize for the much more
frequent runners with lower ceilings rather than weakening its general rules to
extract TOAD's entire tail.

If enough comparable cases accumulate, test a separate exceptional-runner re-entry
override: require a fresh four-pulse qualification after exit, five-minute buy volume
above its level at the prior exit, at least 60% buy share distributed across multiple
buckets, and renewed price advancement. Cap it at two half-sized re-entries per mint
per day. This is research backlog only and is not enabled in live or replay rules.

## Reliability and storage

- No watchdog and no automatic restart.
- Fatal errors print their complete context, are stored in `run_errors`, mark the run
  as failed, and leave the process stopped.
- Live status is a small indexed summary. Full CSV reports are generated only during
  graceful shutdown, not every 30 seconds.
- Helius prices and gate evaluations are persisted at most once every five seconds;
  exact flow events remain available for later replay.
- Streaming usage is metered continuously and stops at a configurable credit ceiling.

## Build and run

```bash
cd /Users/ibrahim/anon_code/kill_trenches
cargo build --release --bin strategy4_live_paper
./target/release/strategy4_live_paper
```

## Historical candidate replay

Replay has no transaction-count limit. It fetches the historical tape once, caches
it, and automatically reports all three standard methods:

1. `standard`: immediate exhaustion exit, three possible re-entries, and the
   original three-second negative-flow confirmation.
2. `patient_90s`: exhaustion must persist for 90 seconds, negative flow must
   persist for 30 seconds, and up to three re-entries are permitted.
3. `staged_runner`: inherits the patient rules; above +100%, sell half on
   exhaustion and give the remainder a 90-second confirmation window.

Every re-entry starts a fresh candidate episode, reapplies the complete entry
evaluation, and requires at least 60% buy share over the latest ten seconds. These
variants affect replay only; the live strategy's cooldown remains unchanged.

```bash
s4replay MINT "YYYY-MM-DD HH:MM:SS" "YYYY-MM-DD HH:MM:SS"
```

Default database:

```text
/Users/ibrahim/anon_code/kill_trenches/data/strategy4_helius_live_paper.sqlite
```

Default report directory:

```text
/Users/ibrahim/anon_code/kill_trenches/data/strategy4_helius_live_report
```

## Environment levers

```text
JUPITER_API_KEY                    optional free Jupiter key
SOLANA_WSS_URL                     Helius WebSocket endpoint (required)
SOLANA_RPC_URL                     optional; derived from SOLANA_WSS_URL
S4_POLL_SECONDS                    default 30
S4_DISCOVERY_MIN_BUY_SHARE         default 0.55
S4_DISCOVERY_MIN_BUY_DELTA_USD     default 250
S4_OBSERVER_INTERVAL_SECONDS       default 60
S4_OBSERVER_BATCH_SIZE             default 100
S4_OBSERVER_RETENTION_HOURS        default 6
S4_MIN_LIQUIDITY_USD               default 0
S4_FLOW_WINDOW_SECONDS             default 300 (buy-exhaustion window)
S4_EXIT_BUY_EXHAUSTION_RATIO       default 0.70 (exit after 30% decay from peak)
S4_EXIT_EXHAUSTION_MAX_BUY_SHARE   default 0.50
S4_EXIT_FAST_WINDOW_SECONDS        default 30 (negative-catalyst window)
S4_EXIT_FAST_BUCKET_SECONDS        default 5
S4_EXIT_MIN_SELL_SHARE             default 0.53
S4_EXIT_MIN_NET_SELL_USD           default 2000
S4_EXIT_MIN_NET_SELL_LIQUIDITY_RATIO default 0.05
S4_EXIT_MIN_ACTIVE_BUCKETS         default 2
S4_EXIT_NEGATIVE_CONFIRMATION_SECONDS default 3
S4_MAX_HOLD_SECONDS                default 10800
S4_NOTIONAL_USD                    default 100
S4_MAX_EXACT_CANDIDATES            default 8
S4_MAX_CANDIDATE_POOLS             default 1
S4_MAX_HELIUS_CREDITS              default 100000
S4_METRIC_PERSIST_SECONDS          default 5
S4_PAPER_DB_PATH                   default ./data/strategy4_helius_live_paper.sqlite
S4_REPORT_DIR                      default ./data/strategy4_helius_live_report
```

Jupiter remains a discovery and rejected-universe research source. It does not drive
candidate entries, position marks, or exits after promotion.
