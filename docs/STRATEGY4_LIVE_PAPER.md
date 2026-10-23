# Strategy 4 Helius-event live paper trader

This binary observes Jupiter for discovery and paper-trades only. It contains no
transaction sender and cannot place a real trade.

## Pipeline

1. Pulse Jupiter `toptrending/5m` every 30 seconds.
2. Count a pulse when five-minute buy volume exceeds the dynamic floor, activity
   advances, and either buy share is at least 55% or a guarded high-turnover
   exception qualifies.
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
- Live tradable market-cap range: $150K to $10M. Replay intentionally has no upper
  ceiling so high-cap exceptions can be studied without changing live risk controls.
- Standard discovery buy share: at least 55%.
- High-turnover discovery exception: Jupiter top 10, at least 50% buy share,
  buy volume at least twice the dynamic floor and 1.5% of market cap, and at
  least 10% five-minute price advancement.
- Dynamic buy-volume floor:
  `max($5,000, min(5% of liquidity, $20,000))`.
- After promotion, 75 seconds of exact Helius flow.
- Exact buy share: at least 50%.
- Buys in at least three 15-second buckets.
- Largest buy at most 40% of rolling buys.
- Locally derived price advances at least 2%. Run-up from the confirmation-window
  low remains recorded for analysis but never blocks the initial $5 probe.
- If price is at least 15% below the candidate's post-promotion high, entry is
  blocked until a fresh 30-second Helius window has at least 55% buy share, 2%
  price advancement, and buys distributed across multiple buckets.
- Candidate timeout: five minutes.
- No fixed post-expiry or post-trade cooldown. Ending an episode resets its
  Jupiter streak; the mint must earn four newly qualifying pulses before it can
  be promoted again.
- Start with a virtual $0 probe. After the original confirmation, advance total
  exposure through $50, $100, and then remaining available cash. Every stage after $50
  requires a completely fresh 30-second Helius window after the preceding fill:
  at least 52% buys, buys in two 15-second buckets, sufficient prorated buy volume,
  no concentrated buyer, and at least 2% additional price advancement. An inherited
  impulse therefore cannot confirm its own next throttle stage.
- The $50 position must itself reach +10% before increasing to $100. The weighted
  $100 position must reach +20% before remaining cash can be deployed. A brief
  qualifying burst therefore risks only the smaller tranche unless it produces
  enough actual price extension to earn more capital.
- Reaching +20% at $100 does not by itself permit the final throttle. The newest
  30 seconds must contain at least 100 buys with broad participation, and this
  must happen within 120 seconds of reaching $100. A later burst starts over.
- Paper account starts at $500. Open exposure reserves cash; new entries and scale-ins
  are rejected when available paper cash is insufficient.

## Exit

- Five-minute buy exhaustion: rolling buy volume falls to 70% or less of its peak
  while buy share is 50% or lower, and the condition persists for 90 seconds.
- Fast negative catalyst: completed 30-second flow is at least 53% sells, net selling
  exceeds both $2,000 and 5% of scaled liquidity, spans two five-second buckets, and
  persists for 30 completed seconds.
- Emergency loss cap: -15%. Virtual probes have no capital at risk; the cap only
  becomes financially relevant after the first funded stage.
- Price declines alone do not close a profitable trade; they are context for the
  volume/flow invalidation rules.
- On the first qualified full-size profit-guard pullback, trim 40% and leave 60%
  exposed until sustained flow exhaustion or a negative catalyst. This avoids
  treating an ordinary volatile pullback as a terminal top.
- Maximum hold: three hours.
- Paper fills: 50 bps entry slippage, 50 bps exit slippage, and 30 bps round-trip fees.

## Requalification and exceptional multi-leg runners

The TOAD replay (`A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump`, August 8,
2026) entered near $216K market cap and exited near $1.88M for approximately
+766.5% net. It later continued toward $18M, but launches with that many distinct
legs are exceptionally rare. Strategy 4 should currently optimize for the much more
frequent runners with lower ceilings rather than weakening its general rules to
extract TOAD's entire tail.

Generic fresh-flow requalification is enabled: after any expiry or closed trade, a
mint may return only after four new qualifying Jupiter pulses and a completely new
Helius entry confirmation. This permits BILLY-style second legs without creating a
special TOAD mode. More aggressive scaling or relaxed exits for exceptional runners
remain research backlog.

## Separate regime: high-cap stair-step trends

CATE (`Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump`) demonstrated that removing
the $10M ceiling does not make the low-cap Strategy 4 engine suitable for higher-cap
trends. CATE climbed from roughly $10M toward $80M across multiple days, but a
recurrent-candidacy replay over the first August 1 window produced 43 activations,
eight $20 probes, six losses, two small wins, and -$3.807 total P&L. None of the
probes reached the +20% scale-in condition.

The failure was temporal-regime mismatch, not absence of an uptrend. The engine
bought short five-minute bursts of local strength and then sold ordinary local
consolidations when five-minute buy flow appeared exhausted. Repeating this process
inside an obvious hourly uptrend created small cuts and repeated modeled costs. A
one-hour chart can trend strongly while containing many five-minute drawdowns and
buy-flow lulls that invalidate the current scalp logic.

Conclusion: keep the $10M live ceiling for the low-cap runner strategy. Treat
approximately $10M-$100M catalyst/stair-step runners as a separate research lane
with relative-volume discovery, longer 30-minute/hourly flow context, structural
trend invalidation, and independently calibrated scaling and exits. Do not weaken
the low-cap engine or tune it to CATE alone. Replay may ignore the ceiling for
research, but an uncapped replay result must not be interpreted as validation for
live trading.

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

Replay has no transaction-count or market-cap ceiling. It fetches the historical
tape once, caches it, and reports only `current_live_strategy`: a $20 probe, then
replay-only portfolio scaling after +20% persists for 30 seconds and the complete
75-second Helius entry-flow gate still passes. Total exposure is capped at 1% of
reported pool liquidity. Every post-exit re-entry begins with a new $20 probe after
fresh two-minute flow; it never inherits full size from the prior position. The
$150K floor, -15% emergency cap, and current volume-based exits remain in force.
Live paper sizing is unchanged by this replay experiment.

Because historical Jupiter rankings are unavailable, a long replay uses a declared
proxy for repeated promotion. Once dormant, the mint is re-armed after fresh
two-minute flow shows at least $5K of buys, three active buy buckets, 2% price
advancement, and either 55% buy share or the high-turnover exact-flow proxy. Every
re-arm then reapplies the full entry engine. Output
labels the hindsight-only whole-tape move as `full_window_path`; it does not imply a
position captured that path. Multi-day tapes can consume several gigabytes while
decoding, so use narrower cached windows until replay decoding becomes streaming.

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
S4_DISCOVERY_TURNOVER_MIN_BUY_SHARE default 0.50
S4_DISCOVERY_TURNOVER_BUY_MULTIPLE default 2.0
S4_DISCOVERY_TURNOVER_MCAP_RATIO   default 0.015
S4_DISCOVERY_TURNOVER_MIN_PRICE_CHANGE_PCT default 10
S4_DISCOVERY_TURNOVER_MAX_RANK     default 10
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
S4_EXIT_NEGATIVE_CONFIRMATION_SECONDS default 30
S4_REBOUND_DRAWDOWN_TRIGGER_PCT    default 15
S4_REBOUND_CONFIRMATION_SECONDS    default 30
S4_REBOUND_MIN_BUY_SHARE           default 0.55
S4_REBOUND_MIN_PRICE_RETURN_PCT    default 2
S4_MAX_HOLD_SECONDS                default 10800
S4_NOTIONAL_USD                    default 100
S4_COMPOUND_PORTFOLIO_AFTER_PROBE  default false (enabled in the current experiment)
S4_COMPOUND_SCALE_REQUIRES_ENTRY_GATE default false
S4_COMPOUND_SCALE_LIQUIDITY_FRACTION default 1.0 (no liquidity-percentage cap)
S4_PROBE_FRACTION                  default 0 (virtual probe; first funding is $100)
S4_SCALE_STAGE_ONE_USD             default 100
S4_SCALE_STAGE_TWO_USD             default 300
S4_SCALE_STAGE_THREE_USD           default 300 (no late third add)
S4_SCALE_STAGE_FRESH_WINDOW_SECONDS default 30
S4_SCALE_STAGE_MIN_BUY_SHARE       default 0.55
S4_SCALE_STAGE_MIN_ACTIVE_BUCKETS  default 2
S4_SCALE_STAGE_MIN_PRICE_RETURN_PCT default 2
S4_SCALE_STAGE_TWO_MIN_RETURN_PCT  default 10
S4_SCALE_STAGE_MAX_PRE_SCALE_RETURN_PCT default 30
S4_FULL_SCALE_MIN_RETURN_PCT       default 20
S4_FULL_SCALE_REARM_PULLBACK_PCT  default 0 (disabled)
S4_PROBE_SCALE_MIN_AGE_SECONDS       default 45
S4_PROBE_SCALE_MAX_RUNUP_PCT         default 40
S4_PROBE_SCALE_MIN_BUY_SHARE         default 0.515
S4_PROBE_HARD_STOP_LOSS_PCT          default 50
S4_PROBE_PROFIT_GUARD_TRIGGER_PCT    default 20
S4_PROBE_PROFIT_GUARD_MAX_PULLBACK_PCT default 20
S4_PROFIT_GUARD_TRIGGER_PCT          default 50
S4_PROFIT_GUARD_MAX_PULLBACK_PCT     default 20
S4_MAX_EXACT_CANDIDATES            default 8
S4_MAX_CANDIDATE_POOLS             default 1
S4_MAX_HELIUS_CREDITS              default 100000
S4_METRIC_PERSIST_SECONDS          default 5
S4_PAPER_DB_PATH                   default ./data/strategy4_helius_live_paper.sqlite
S4_REPORT_DIR                      default ./data/strategy4_helius_live_report
```

Jupiter remains a discovery and rejected-universe research source. It does not drive
candidate entries, position marks, or exits after promotion.
