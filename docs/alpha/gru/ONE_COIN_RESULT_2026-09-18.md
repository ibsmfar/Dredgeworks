# One-coin Alpha trial — September 18, 2026

Completed exactly one training epoch and one frozen-weight replay on an August 4
coin. This is an in-sample plumbing/learning check, not a trading backtest or
evidence of predictive performance on unseen coins.

## Selection and data

The user relaxed earliest-graduation selection to any first-day coin. Selected
the first eligible self-contained SOL coin in the smallest August 4 shard,
without selecting on returns or model results:
`2xaWURVLLg5MHRnXXTr3Tq7PMYukMx2RDZRDGSvkpump`.

The opening transaction passed the >=100-SOL individual-buy filter. The earlier
opening audit also records this transaction as containing no buys. All 31,674
decoded swaps were processed as context. There were 31,505 five-minute labels;
146 endpoints were too stale and 23 exceeded coverage. Those observations still
updated context but did not contribute a target loss.

The manifest contains three transformed nine-feature examples and three checked
five-minute target examples. For example, the first mark of
0.00000040715327369121663 SOL/token is paired with the mark at exactly 300 seconds,
0.0000005199956886531642 SOL/token: +27.715%, bucket 4.

## Training result

| Measurement | Before training | Frozen replay after one pass |
|---|---:|---:|
| Probability loss (cross-entropy; lower is better) | 1.63931 | 1.65796 |
| Brier score (lower is better) | 0.81367 | 0.81972 |
| Most-probable bucket accuracy | 13.61% | 16.28% |

657 optimizer updates; finite weights; weight-change L2 norm 1.20788. The final
model chose only buckets 1 and 2 as its most likely class. Always choosing this
coin's most frequent bucket would yield 30.80% accuracy; that is a retrospective
descriptive baseline, not a causal trading strategy.

The probability forecast worsened slightly. The small increase in accuracy does
not establish learning useful distinctions. No extra epochs or tuning were run.
The metrics do not diagnose the cause or show that the GRU approach cannot work.

## Artifacts and implementation fixes

- [Manifest and input/target checks](../../../alpha/generated/gru_trials/one_coin_20260918_v3/manifest.json)
- [Metrics and confusion matrices](../../../alpha/generated/gru_trials/one_coin_20260918_v3/report.json)
- [Saved weights](../../../alpha/generated/gru_trials/one_coin_20260918_v3/trial.pt)
- [Explicit settings](../../../alpha/gru/one_coin_trial_2026-09-18.json)
- [Historical FX reference](../../../alpha/gru/sol_usd_2026-08-04_trial.json)

v1 was cancelled during the slow archive lookup, before training. v2 located the
data using bounded sequential reads but stopped because the new loader mistakenly
accepted only full-page archives. The archive writer supports
`helius-swap-decoder-page-v1` as well; the adapter now accepts that format with the
existing per-page checksums, page-chain checks, and strict feature checks intact.
A regression test covers this version. v3 is the only real training run.

The convenience selector scans one 504 MB archive sequentially and keeps only
page offsets in memory, shared across candidate checks. No transaction database,
raw-data copy, fitted normalization, live deployment, or bundle features were added.
Twenty synthetic tests passed before the successful run.
