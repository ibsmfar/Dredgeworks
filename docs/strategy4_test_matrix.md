# Strategy 4 decision-test matrix

This suite tests the trading algorithm, not stable plumbing. Synthetic market
paths provide deterministic Jupiter snapshots and exact-flow swaps to the real
Strategy 4 engine. Temporary SQLite exists only because the engine persists its
paper state there; RPC behavior, SQL implementation details, logging and shell
scripts are out of scope.

## Two distinct layers

- **Black-box scenario contracts:** describe only the coin's price/flow path
  and grade economic outcomes. They do not require a particular guard, entry
  branch, scale count or exit reason.
- **Narrow rule tests:** verify individual calculations and arbitration so a
  coding mistake is easy to locate. These are implementation tests, not the
  strategy's scorecard.

Changing the algorithm is allowed to change every internal branch while the
same black-box scenarios and outcome contracts remain stable.

## What passing means

| Situation | Outcome contract |
|---|---|
| Large runner | If the path supplies at least 200% MFE, realize at least 80% net return and capture at least 40% of MFE |
| False impulse before funding | Commit no capital and book no imaginary PnL |
| Post-confirmation instant rug | Close with no more than one first tranche exposed; current bound is 70% / $105 on a $150 tranche |
| Observable orderly reversal | Close the funded trade within 20% / $30 loss on a $150 tranche |
| Mixed mini-portfolio | Runner profit must exceed the modeled false-start and rug losses combined |

These are minimum acceptable bounds, not claims that the thresholds are
optimal. More market-path families should be added without encoding how the
algorithm is expected to reach the result.

## Pipeline coverage

| Stage | Scenarios locked by tests |
|---|---|
| Radar | Three fresh qualifying pulses; cached pulse is neutral; low raw volume, low relative volume, sell-heavy flow and market-cap ceiling are rejected |
| Promotion and investigation | Exact-flow readiness clock does not reset; unsupported pool removes only its own candidate; an unqualified candidate expires without funding |
| Exact entry gate | Passing boundary; missing readiness; insufficient history; low rolling buys; low buy share; too few active buckets; market cap below floor |
| Virtual probe | Capital remains zero; age and continuing flow are required before funding; hard invalidation and profitable round-trip rejection cost zero dollars; funded-only HA exits cannot close it |
| First funding | A qualifying probe funds exactly the first tranche and cannot fund early |
| Scaling | A completed green 5m HA permits the second tranche; losing positions and prices below the previous fill cannot be averaged down; late and decaying inherited impulses cannot scale |
| HA interpretation | Green/red candle state; future events ignored; weak red pause, doji and upper-wick rejection are noise; material red body is meaningful |
| Cost-basis protection | Requires funding, inadequate projected cushion, projected red 5m structure, two meaningful red 1m closes and weak flow |
| Emergency exit | Raw-price shock works without sell-share confirmation and is tested at both sides of its exact boundary |
| Exit arbitration | All 16 combinations of funded/raw-shock/cost-basis/red-5m state; priority is raw shock, then cost basis, then completed red 5m HA |
| Re-entry | Exit locks ordinary radar; red resets the HA sequence; two fresh green 5m closes inside the watch open one tranche only |
| Multi-candidate isolation | One unsupported candidate cannot terminate or corrupt another candidate |
| Payoff shape | Black-box contracts grade MFE capture, realized return, capital exposed, maximum loss and aggregate ending PnL |

## Scenario classes

- Dead-on-arrival / no exact continuation.
- One-candle impulse that fails before capital is committed.
- Virtual winner that round-trips before confirmation.
- Smooth runner with early funding and one scale.
- Weak red pause inside a valid uptrend.
- Cost-basis danger before a 5m HA close.
- Instant one-second rug / gap through the curve.
- Post-exit renewed campaign.
- Stale/cached discovery data.
- Unsupported pool alongside a healthy candidate.

## Commands

```sh
cargo test --bin strategy4_live_paper engine::tests
cargo test --all-targets --no-fail-fast
```

The synthetic payoff test is a regression invariant, not evidence of live
edge. Chronological replay controls and forward paper runs remain the proof for
profitability and scenario frequency.

## Known algorithm gaps

- Bundle/cornered-supply fingerprint is not yet an entry rule, so there is no
  pass/fail decision to unit-test yet.
- Jupiter ranking latency is external data quality, not a deterministic engine
  decision; replay and live telemetry must validate it.
- Slippage under a literal zero-liquidity rug is execution modeling, not entry
  logic; the raw-price-shock test only guarantees the algorithm exits at its
  first observable mark.
