# Corrected execution checkpoint — October 13, 2026

## Latest: full Genesis with price barriers

User-authorized full replay completed in
`zeta/generated/genesis_causal_price_barriers_20261013_v1`.
This section supersedes the earlier net-liquidation exit policy **for this research
run only**. The optional execution adapter was not changed or activated by this run.

All 1,000 original Genesis coins, three unchanged models and saved predictions,
and fixed 0.5% development signal-rate cutoffs were used. No fitting or cutoff
search. Recording coverage: August 30 04:18:28 through September 3 15:52:13 UTC,
2026. This previously examined cohort is not a fresh holdout.

Each model had a separate $100 initial bankroll and $1 entries. Admission retained
the $1,000 physical-quote liquidity floor, 1% entry/aggregate-exit impact limits,
winner-only adds, one pending order per coin, and 100-position maximum. Entries
use exact signal transaction states; fills use arrival states with 1% buy minimum
output tolerance. +20%/-10% barriers use effective marginal pool price relative
to the price immediately **after the modeled entry swap**, with a 300-second
timeout from fill. Costs do not change those triggers; actual modeled cash flows
determine PnL. Buy/sell delays are 0.8641496000/0.9009818556 seconds. Network fee
assumption: 10,000 lamports per attempt, including rejected buys. Pool fees use
the historical tape rates.

| Model | Closed trades | Failed buys | Winning closed trades | Net PnL |
|---|---:|---:|---:|---:|
| Zeta1 (original) | 412 | 166 | 42.48% | -$9.12 |
| Zeta3 equal_coin | 337 | 95 | 42.14% | -$9.88 |
| Zeta3 unnormalized | 380 | 143 | 43.68% | -$7.15 |

PnL includes failed-buy fees and uses the initial cohort SOL/USD reference for
the cash-book dollar conversion. Entry budgets retain each tape's daily FX.
The dollar losses are also -9.12%, -9.88%, and -7.15% of each initial $100 book;
these are whole-recording-window results, not daily returns. All three books
closed fully, with zero unresolved inventory. No fees from failed sells occurred.
Different timing, admission and exit rules changed together; comparison with
older results does not isolate any individual correction.

Verification: 15 replay tests; a 25-coin preflight; independent integer arithmetic
and barrier-condition checks of all 1,533 submitted orders; independent exact
signal-origin and arrival-index checks; all input/source hashes rechecked after
the runs; all 16 completed output hashes verified. Details are in the per-model
`*_ARITHMETIC_AUDIT.json` files and the adjacent
`genesis_causal_price_barriers_20261013_v1_verification.json`.

Remaining simulation assumptions: existing token accounts (no setup costs), no
additional feed delay, hypothetical fills after all chain events at their whole
second, and own reserve impact reset by the next historical snapshot. Tapes lack
separate locked fee balances, so the spendable-vault gate assumes zero locked
quote; that assumption has not been verified. Signed virtual reserve offsets
are included in effective pricing. This is an offline baseline with stated
limitations, not validated executable profitability.

Reproduce into a new directory from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv-ml/bin/python -m zeta.research.causal_replay.run_genesis --coins 1000 --output zeta/generated/genesis_causal_price_NEW
```

The full runner is separate from the original bounded `validate_local` runner.
Saved `PROTOCOL.json` → `cutoffs` contains the cutoffs actually used; older cutoff
fields within the imported `model_specs` are historical metadata only.

## Subsequent protocol verification

Official PumpSwap documentation at
https://github.com/pump-fun/pump-public-docs/blob/main/docs/VIRTUAL_QUOTE_RESERVES_FEE_ADJUSTMENT.md
confirms that v2 retained protocol/creator fees are offset by a negative signed
virtual reserve. Effective pricing remains physical vault plus signed virtual;
do not subtract retained fees a second time from that price reserve. Therefore
missing separate fee balances do not by themselves establish incorrect historical
prices or another blocker to marginal-price relabeling. Their historical effect
on spendable liquidity/boost accounting has not been established for this cohort.

Verification found an erroneous nonnegative-virtual check in the new policy.
It has been removed; a regression test using the documented fee-sweep example
verifies unchanged effective price and buy/sell quotes. Thirteen replay tests now
pass. Preserved v3 artifacts precede this correction and have not been rerun;
their source snapshots remain unchanged. The earlier claims below about missing
fee balances should be read with this narrower scope.

This is a separate implementation checkpoint, not a profitable strategy or a
corrected-label model. Original models, labels, completed replay folders, wallet
configuration, launch settings and readiness flags are preserved. No external
drive access, RPC, training, process launch or real orders were performed.

## Implemented

- `engine.py`: ordered transaction events. A signal's admission uses its exact
  source transaction, never the final transaction from the same second. Delayed
  feed delivery retains the identity of the delivered observation.
- A buy is submitted after its local checks. At arrival only pool arithmetic and
  its encoded minimum output can reject it. There is no hypothetical on-chain
  portfolio-profit/liquidity guard and no free late cancellation.
- Unknown execution state stops the diagnostic with pending funds/inventory
  retained and `net_usd_fixed_fx: null`. It is not interpreted as a free failure,
  zero loss, successful exit, or opportunity to continue an unverified bankroll.
- Known failed submitted orders pay the scenario fee. Failed sells keep inventory
  and use bounded, fee-funded retries. Hitting the retry limit leaves an explicitly
  incomplete book, not a discarded position. Timeout runs without market swaps.
- Own fills update shared reserves and recheck remaining open lots immediately.
- `zeta/execution/causal_policy.py`: common integer pool arithmetic, spendable
  quote liquidity floor, winner-only adds, one pending order per coin and fixed
  1% buy/aggregate-exit impact checks. Global cash/capacity remain caller controls.
- Position exits trigger on a size-specific net liquidation quote: sell proceeds
  less acquisition spend, actual buy submission fee and allowed exit fee, divided
  by acquisition spend. **The +20%/-10% thresholds now refer to that net quote.**
  This is a deliberate new policy definition, not a one-line repair to old PnL.
  It still cannot guarantee the eventual fill price or cap a discontinuous loss.
- `PolicyAdapter` applies those rules to the execution engine's cached pool state
  before admission and again before submission. No research imports enter live
  execution. Corrected-policy identity is pinned in its ledger; matching-policy
  restarts retain pending inventory, and legacy/mismatched-policy resumes fail.
- `DailyFeatureFX` supplies the same fixed pre-day Toronto SOL/USD convention used
  in historical features. Missing/late/forward-filled reference data disables
  eligibility; no fallback to current spot. Current spot may still size orders.
  Activation backfills preserve the selected feature-FX convention.

## Labels and model

The prior post-swap audit already implements the corrected active-row gross
marginal target. It remains unchanged. That target uses `(physical+virtual)/base`
at ordered post-transaction origins and future states, with +20%/-10%/300 seconds.
It excludes costs and order size. It is an opportunity target, **not** the new
net-liquidation execution outcome; label precision must not be called trading
win rate. No corrected model or new cutoff was fitted or selected.

Verified complete pool histories for the retained 4,992 training / 468 selection /
963 evaluation coins are still missing. Quiet-row alignment and corrected
four-second severity reconstruction remain required before fitting. The local
Genesis tapes have zero overlap with those cohorts. No protected storage was
accessed to fill that gap.

## Execution integration status

The corrected path is explicitly selected with `Runtime(...,
execution_policy=Policy(), feature_fx=DailyFeatureFX(local_reference_directory))`.
It needs the prepared builder's `policy_pool` interface, explicit fees and an
initially flat ledger for migration. Matching-policy recovery may contain open
orders. No CLI switch or default change enables it. Existing mark-fill paper mode
is rejected for this policy, because its synthetic fills would undermine the
comparison. The ordinary existing launch path remains the historical policy.

Prepared builder quote parity and policy integration are offline-tested. This
does not certify current fee tiers, feed delivery, account initialization, or real
execution. Cached protocol/creator balances can lag between metadata refreshes.
No live-readiness flag was changed. Sell minimum proceeds remain zero as in the
existing builder; this is an explicit unresolved exposure, not a downside limit.

## Bounded real-data diagnostic

`validate_local.py` uses only the first 25 original Genesis cohort rows, selected
before outcomes. It verifies feature-cache/tape/model/prediction hashes, exact
origin ages, metadata coverage, and saved 0.5% development cutoffs. Inputs are
rechecked after the run. Local paths are checked for symlinks before file reads.
Outputs must go to a new directory. Replay source snapshots accompany the final
checkpoint so later edits cannot silently change what was tested.

Three unchanged models times four scenarios = 12 books:

1. Historical mean-delay proxy; explicitly zero extra feed delay.
2. One-second feed delay plus 1.4-second buy/sell delays.
3. The first sell submission fails and pays its fee, then retries.
4. Persistent own-reserve deltas instead of resetting at each historical state.

Scenario 4 is a **stress approximation**, not an exact reconstructed market.
Invalid counterfactual reserves stay invalid; they are never clipped. Neither
impact mode models other traders reacting to us. Failure/delay scenarios are
assumptions, not estimated probabilities or measured latency distributions.

Final evidence: `zeta/generated/causal_replay_checkpoint_20261013_v3/`.
Earlier local v1/v2 checkpoints are retained as development evidence. v1 preceded
the explicit remaining-lot recheck after own fills; v3 contains the final source.

The small sample produced only 2–4 closed trades per model in the mean-delay
scenario. Its losses and sensitivity differences are not estimates of full-cohort
performance. All 12 books completed without unresolved inventory in this sample.
Do not tune against these results or infer that market impact is solved.

## Remaining limits before any profitability claim

- Historical tapes have only seven pool columns. They omit accumulated locked
  protocol/creator fee balances. The diagnostic explicitly assumes zero locked
  quote; the execution adapter excludes known locked balances. This mismatch is
  not fixed by inventing historical values and blocks an executable-profit claim.
- Whole-second timestamps cannot locate hypothetical fills between actual
  transactions within a second. Arrivals follow all chain observations sharing
  their recorded timestamp. Equal-time cross-coin priority is deterministic mint
  order because tapes lack a complete global slot/index ordering.
- Known fills are treated as observed at the chosen fill-delay proxy. Separate
  landing and confirmation latency and ambiguous receipt recovery are not
  calibrated by this replay. Unknown source states stop rather than fabricate
  such observations; the real engine retains its existing unknown-order recovery.
- Only existing-account books were run. The replay supports separately locked ATA
  deposits but does not reconstruct all setup-account rent or account refunds.
- The net-liquidation policy is new. Price basis, timing and order handling changed
  together; differences from old books cannot be attributed to one fix alone.

## Reproduce offline checks

From `/Users/ibrahim/anon_code/kill_trenches`:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv-ml/bin/python -m unittest discover -s zeta/research/causal_replay/tests -v
PYTHONDONTWRITEBYTECODE=1 zeta/.venv/bin/python -m unittest discover -s zeta/execution/tests -q
PYTHONDONTWRITEBYTECODE=1 .venv-ml/bin/python -m zeta.research.causal_replay.validate_local --coins 25 --output zeta/generated/causal_replay_checkpoint_NEW
```

The runner refuses a pre-existing output folder and any scope above 25 coins.
No output folder is an authorization to restart historical supervisors or trade.
