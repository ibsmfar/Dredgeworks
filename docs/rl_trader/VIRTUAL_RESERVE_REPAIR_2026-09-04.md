# Virtual-reserve reconstruction — deferred, not the active priority

Superseded by the user's narrower [observed-price baseline](OBSERVED_PRICE_BASELINE_2026-09-04.md).
Preserve this work, but do not make detailed AMM reconstruction a prerequisite
for the first price-and-flow learning experiment. Earlier statuses below describe
the curve reconstruction effort, not the new observed-price corpus.

## State at 21:26 UTC

Historical materializers and their supervisors were intentionally stopped:
parents 22942, 44164, 41241, 42977; children 44441, 44221, 43897, 46369.
Their absence was verified with `ps`. Original and partially rebuilt shards
remain intact. The CLI now raises an explicit repair-required error; do not
remove that guard merely to restart jobs. Both v3 market and order-audit market
have training holds. No market training used this corpus.

Live passive collector 42002 remains running. Recent enrichment 40784/40841,
the separate old-day raw-fetch loop, coarse backfill and independent archive
work were not stopped. August 23 twelve-hour extension finished downloading and
archiving before its materializer was stopped. Remaining old-day extensions
22/21/20 in that stopped supervisor are not automatically proceeding.

## Primary evidence

The official [PumpSwap SDK](https://www.npmjs.com/package/@pump-fun/pump-swap-sdk)
version 1.19.0 adds virtual quote reserves to real reserves for curve pricing,
while separately checking real liquidity on sells. Source files inspected:
`package/src/sdk/buy.ts`, `package/src/sdk/sell.ts` in the published tarball.
Tarball SHA256: `e5164e23dc3eb2a8a22c488dce00e21843d00633ac621da88891a2a61a917659`.
The [official IDL](https://github.com/pump-fun/pump-public-docs/blob/main/idl/pump_amm.json)
contains signed virtual quote reserves in BuyEvent, SellEvent, InitBoostEvent,
BoostBuyAndBurnEvent and Pool. Non-boost pools have zero virtual reserves;
missing data does not prove that a pool is non-boosted.

Real archived signature:
`YCRweHt6D4m8AmRhB3ueo7g4xNnXgC1nq5y5c5sVr38d2RASWiTXg8a8pwi8kvZYwoTgtrrykzTKQnBKNfbj6xo`
contains two ordered BuyEvent CPIs for pool
`6t3zyJct5o5p4pnLWc2HbMz34NP21a5KVx3KQUgdPKJW`.
The first has pre-trade base reserve 206900000000000, real quote reserve
67405853768, virtual quote reserve 17584505288, and base bought 2376302863257.
Units here are raw token units/lamports, not dollars.

`ceil((67405853768 + 17584505288) * 2376302863257 / (206900000000000 - 2376302863257))`
is 987478891, exactly the on-chain raw quote. Physical-only arithmetic gives
783169508: about 20.69% too low. The second buy likewise matches within one
lamport only when virtual reserves are included. These values are executable
trade evidence, not an inference from chart appearance.

A diagnostic sample of the first 100 retained successful transactions for each
of the first ten August 24 candidates inspected 1,000 transactions and found
1,002 swap events; all decoded events in that sample carried nonzero virtual
reserves. This is NOT a prevalence estimate for the full corpus. Pools must be
matched explicitly when consuming multi-pool transactions. One transaction can
contain multiple same-pool swaps; preserve their instruction order.

LP/protocol/creator fee rates varied across those events. `buyback_fee_basis_points`
of 5000 is NOT an additional 50% trade charge: the sample's total user quote
equals raw quote + LP + protocol + creator amounts. Do not sum every field that
contains the word fee. Current fee tier tables must not be retroactively imposed
on historical trades. Use causally available event/account data.

## Implemented, not yet integrated

`pumpswap_events.py` decodes authenticated-program CPI events and falls back to
program-scoped logs. It preserves CPI order, avoids counting log mirrors twice,
and retains missing older fields as absent. Unknown/truncated suffixes fail
closed. Tests include actual archived event bytes, exact quote arithmetic,
program scoping, failed transactions, legacy prefixes and malformed suffixes.
All 67 RL tests pass at this checkpoint. This does not certify a repaired corpus.

The generic zero-virtual execution helpers now put aggregate fees on the quote
leg, as Pump's SDK does: raw buy quote multiplied by 1+fee; raw sell quote
multiplied by 1-fee. This leaves zero-fee historical feature generation unchanged.
It is still a floating-dollar approximation without atomic-unit rounding or
per-frame historical fee tiers. Virtual execution itself is NOT implemented yet.

## Required next implementation

1. Reconstruct curve state from ordered pool-matched authoritative events,
   including boost initialization and buy/burn changes. Separate real quote
   liquidity from effective curve quote reserves. Keep signed virtual values.
   Non-swap liquidity changes must update real reserves without forgetting
   virtual reserves. Never silently default unknown curve state to zero.
2. Extend frames, trajectory serialization, feature builder, environment and
   structural checks consistently. Mark price uses effective reserves; executable
   liquidation is limited by real reserves. Audit partial exits and positions
   whose full liquidation exceeds real liquidity; do not count virtual reserves
   as withdrawable money. Consider fee retention and atomic rounding explicitly.
3. Recompute historical gate activation with the corrected curve price and
   actual supply. Physical-only gate discovery could have surfaced coins late
or missed them; repairing only post-activation prices is insufficient.
4. Preserve virtual/boost events in live capture, or explicitly rehydrate their
   original signatures with original receipt times before any training admission.
   Current live recording stays unverified; no policy should start from it yet.
5. Use a new immutable corpus/schema, verify against raw on-chain trades and
   physical liquidity changes, then resume checkpointed raw data processing.
   Do not overwrite old shards or re-label them as corrected. Broader training
   and untouched chronological evaluation remain outstanding.

Ordering-only audit snapshot before this new defect: among 46 rebuilt terminal
campaigns, 43 were identical and three changed prices/features; one changed
duration by one second. `corpus_compare.py` provides the full report comparator,
but the 345-candidate rebuild was stopped before completion because correcting
ordering alone cannot make physical-only pricing suitable for training.

At 21:28 UTC, the separate old repair fetch loop was confirmed completed with
exit 0. All 20 daily `rl_campaign_repair_round1_v1` archive manifests (August
4–23) report complete: 2,559 windows, 7,169,177 transaction records and
13,397,153,224 compressed shard bytes. Last August 4 archive verification is
21:27:42.858049 UTC. These are repair-window records, not unique lifetime
transactions, and the counts do not certify the curve decoder. The files are
available under `data/rl_coin_agent_v2/historical/archive/raw_day_shards/`.
Recent-day downloads still run; old-day raw repair need not be restarted.

## Integration checkpoint — 21:48 UTC

Implemented and tested, but historical CLI remains intentionally guarded:

- Feature schema is now `rl_features_v3_virtual_curve` (135 inputs). Frames and
  immutable shards retain signed `virtual_quote_reserves_usd` separately from
  real quote liquidity. Older shards remain readable for forensics with the
  field absent; the replay rejects that absence. No zero-filling old corpora.
- Execution prices use real+virtual reserves; sells cannot withdraw virtual
  money. Exact over-sized sell quotes fail; the executor can submit a smaller
  executable sale and retains residual tokens. Terminal unsellable residuals are
  explicitly reported as written off, not sold at a fabricated price.
- Simulated fills update the counterfactual pool balances. Subsequent observed
  reserve deltas are applied to those balances; unchanged frames do not refill
  money already withdrawn. An observed complete drain also removes the simulated
  contribution. This is explicitly an exogenous-reserve-delta approximation,
  NOT a complete counterfactual re-execution of other traders on Solana. LP fee
  retention is conservatively ignored at the real-liquidity cap; integer rounding
  and time-varying event fee rates still need production treatment.
- Exposure targets now refer to liquidatable wealth rather than dividing that
  wealth by a mid-price token notional. Repeating 100% on an unchanged market
  holds the position instead of inventing impact-driven sell/rebuy churn. Actual
  simulated trading costs remain; no extra turnover penalty was added.
- Environment checkpoints carry `pumpswap-virtual-exogenous-reserve-deltas-v1`;
  older execution semantics cannot silently load as the new model.
- `curve_decode.py` combines ordered pool-matched authenticated trades with final
  physical vault balances. It includes virtual-only boost changes, preserves
  multiple swaps in a transaction, and uses actual token decimals and event
  supply. It rejects compact-v1 source records and apparent pool swaps missing
  authenticated events instead of calling them inactivity. It is NOT yet wired
  into historical loaders/activation/materialization or the live Rust collector.

Remaining critical assembly: wire `CurveTransaction` through ordered historical
loaders and gate detection, carry known virtual/supply state through non-trade
reserve changes, and use transaction-end state when testing a gate (cannot act
between instructions in one atomic transaction). Multiple same-transaction swaps
need unique instruction identities without pretending they are separate chain
transaction indices. Then rebuild under a new corpus path and audit actual
on-chain trade prices, liquidity limits and activation times before lifting guards.

### New recent-day full source downloader

The old recent supervisor 40784 was stopped after Sep2 and Sep3 compact archives
completed; its Sep1 child 50663 was also stopped. Compact v1 had dropped CPI/log
events, so preserving only balance deltas cannot support the new curve decoder.
Old compact archives/checkpoints are retained and must not be relabeled.

New supervisor PID 50605 / fetch child 50668, session 77409, runs September 3
back through August 25 with eight gzip workers, no credit cap, and full payloads.
Status: `data/rl_coin_agent_v4/recent_curve_source/status.json`.
Policy: `rl_curve_source_v1`; staging: `data/rl_coin_agent_v4/staging/raw_day_shards`.
External archives use that distinct policy namespace. The planner maps this name
to exactly the existing v4 information-window selection; only retention and
namespace changed. It is not a new outcome-selected sample. `run_recent_rl_enrichment.py`
now defaults to this full-data workflow; do not revive the former compact owner.

A CPU software smoke test completed three optimizer steps on three **synthetic**
trajectories under `data/rl_coin_agent_v4/software_smoke/virtual_curve_20260904/`.
It verifies the revised feature/store/replay/learner plumbing only, not market
learning or edge. Never use its weights as a trained market policy.
