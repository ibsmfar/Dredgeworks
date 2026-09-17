# Active priority: learn from observed price and flow first

This decision supersedes the virtual-reserve reconstruction priority. The user
explicitly chose a simpler learning experiment on September 4. Do not resume
pool-simulator refinement or the stopped physical/virtual reconstruction queues
as a prerequisite for this baseline. Preserve their artifacts for later work.

## Immediate deliverable

A small verified historical replay batch, one recurrent five-action policy
training run, and chronological out-of-sample comparison with simple baselines.
Live data capture and full-source downloads continue independently. Paper only.

## Baseline contract

- Inputs: actual decoded swap prices, buying/selling flow and participation,
  rolling historical context, bundle estimates and position state. One-second
  frames, decisions every 30 seconds; no virtual-reserve feature or inferred
  curve price. Schema `rl_features_v4_observed_swaps` has 134 features.
- Activation: apply the agreed $120K–$7M / max($10K, 0.5% market cap) five-minute
  buy-volume / 48% buy-share gate to observed prices. Use causally known event
  supply where available, otherwise the launch supply estimate. Require the
  trailing five-minute market coverage. Report whether all earlier history is
  covered; do not call first available verified activation first lifetime entry.
- Never interpolate missing transaction flow or interpret collection gaps as
  quiet activity. Prices can carry forward during PROVEN inactivity, with the
  stale-price feature set. Keep the entire covered campaign while flat/after exits.
- Simple execution: an action can fill only in a later completed second with an
  observed trade and positive physical pool reserves, before the next decision.
  It uses that second's final observed trade price. This is an explicit one-second
  paper approximation, not exact queue position or guaranteed live fills.
- Initial cost scenario: 0.3% swap fee, 0.5% adverse slippage per side, $0.001
  network cost per trade. These are EXPERIMENT ASSUMPTIONS, not assertions about
  exact historical fees. Maximum per-action trade notional is 5% of observed
  quote reserves. Vary costs when evaluating the SAME frozen policy.
- Reward remains log marked account equity. Exit-cost allowance is included in
  inventory marks. No hindsight missed-runner, pullback or arbitrary turnover
  penalties. $500 starting paper equity, long-only, no leverage.
- Retirement remains five minutes below $70K or 30 minutes below the meaningful
  volume threshold. A data horizon ending first requires extension, not a fake
  terminal loss. Terminal unsold inventory is explicitly MARKED, not called a
  successfully executed sale. Report this in evaluation.
- Pilot selection: first 30 manifest coins for Aug22 and first 30 for Aug23,
  independent of their outcomes. This inherited candidate population is NOT a
  demonstrated representative sample of all graduates; report exclusions. Split
  available validated campaigns by time/mint, purge boundary overlap, fit scaling
  on training only, leave final test untouched until the policy is frozen.

## Artifacts and commands

Current pilot outputs: `data/rl_coin_agent_v5/observed_market_complete_source` and
`data/rl_coin_agent_v5/historical_complete_source`. These join the original full
`causal_enrichment_v4_information` archive with `rl_campaign_repair_round1_v1`.
The earlier repair-only store is diagnostic, not the training input. Builder:
`python -m rl_trader.curve_corpus --representation observed ...`.
The shared loader name does NOT mean curve pricing is used. This path reuses
authenticated swap extraction, verified raw archives, ordering and coverage.
Historical v3 and v4 curve stores stay blocked; do not relabel or overwrite them.

Keep a construction hold until the observed-price structural audit passes. Then
run the existing `split`, `train`, and `evaluate` workflow with the new schema
and `observed-next-swap-fixed-cost-v1` environment. No existing curve-model or
synthetic weights are a trained observed-price policy.

## Detour rule

Ask whether a problem could invalidate the IMMEDIATE learning result, whether a
simpler guard can handle it, and whether it must be addressed now. Future leakage,
wrong swap amounts/order and collection gaps matter now. Detailed AMM mechanics,
atomic rounding and elaborate liquidity simulation are deferred unless a measured
sensitivity shows they change the conclusion. No promise of trading edge.

## Narrow price-quality correction — 9:00 PM EDT

Raw evidence confirmed five 5–10-lamport trades producing +65% to +400% marks.
New construction uses `--representation observed-clean`, contract
`observed-swap-price-flow-v2`, schema `rl_features_v5_observed_price_quality`.
All transactions remain in flow, counts, participants and activity. Only trades
with at least $0.01 of causal USD quote value update the representative price,
price range, market-cap gate or paper-fill reference. No return clipping.
When only smaller trades occur, preserve the last usable mark and mark price
as stale while retaining their activity. Zero-quote sells are recorded as flow
with no usable price and an undefined fee ratio, not zero-price rugs.

One cent is a transparent measurement-floor assumption, not a learned trading
filter or a claim that dust conveys no information. Genuine material-volume
crashes remain untouched. Test causal feature/fill consistency; inspect changed
activation/retirement times when comparing old/new materializations.

Build under `data/rl_coin_agent_v6/`, never mix v4 and v5 feature semantics or
overwrite frozen pilot artifacts. The old pilot remains a mechanics result;
the expanded old-schema stores remain blocked. There is no live deployment.
