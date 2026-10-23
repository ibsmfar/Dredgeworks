# Fixed LightGBM trial — October 1, 2026

Completed one user-authorized fit, without hyperparameter tuning, early stopping,
probability calibration, or test-cohort evaluation. Fit took 28 seconds.

## Contract

Same frozen Alpha cohort: 100 training coins (August 4) and 50 validation coins
(August 8). Identical cached five-minute labels, origin masks, equal coin weighting
and 80/20 active/quiet mass. 437,880 scored training rows and 256,448 validation
rows. Internal transaction swaps remain feature history, not separately graded
examples. No raw archives or previous model artifacts were modified.

21 inputs: all 11 quiet-aware GRU channels, including age since graduation
(original age_seconds / 43200), plus 10 causal rolling summaries: log returns over
30/120/300 seconds; log1p total USD volume and buy-volume share over 30/120 seconds;
log1p transaction counts over 30/120 seconds; 120-second population standard
deviation of consecutive transaction-end log-price changes. This volatility is
an event-based statistic, not a time-normalized volatility estimate.

Windows are (t-window,t], using only current/past rows in event order. Later events
at the same second are excluded. Young-coin return anchors fall back to the first
observed swap mark; other summaries use available history. Empty-window volume,
counts and volatility are zero; empty-volume buy share is .5. Quiet ticks are not
transactions. Cached kind flags omit zero-output final sell boundaries; exact
transaction boundaries were recovered from verified local raw sources only for
those affected coins, and counts matched cached audits for all 150 coins.

Fixed configuration: 300 trees, learning rate .04, 15 leaves, depth 5, minimum
200 rows per leaf, row/column sampling .8, L1 1, L2 5, seed 7, two CPU threads.
Relative loss weights are unchanged but globally normalized to training row count
so LightGBM Hessian regularization operates at a conventional scale. Validation
was not used to select tree count, parameters or features.

## Active observations, equal coin influence

| Metric | Training | Validation |
|---|---:|---:|
| Accuracy | 0.754680 | 0.615089 |
| Macro-F1 | 0.634233 | 0.357272 |
| Balanced accuracy | 0.577235 | 0.362033 |
| Cross-entropy (lower better) | 0.692483 | 1.144813 |
| Brier (lower better) | 0.337635 | 0.555247 |

The train-fitted active/quiet frequency baseline has active CE 1.337743 on train
and 1.351607 on validation. LightGBM validation CE improves by 15.30%; validation
accuracy is 61.51% versus baseline 51.38%. Weighted active/quiet CE is .609017 on
train and .980183 on validation; active and quiet reports are saved separately.

| Five-minute bucket | Train precision | Train recall | Validation precision | Validation recall |
|---|---:|---:|---:|---:|
| Below -20% | 74.31% | 97.94% | 63.47% | 95.00% |
| -20% to -5% | 67.84% | 40.69% | 35.02% | 14.41% |
| -5% to +5% | 75.94% | 68.12% | 65.26% | 59.23% |
| +5% to +20% | 85.49% | 30.29% | 8.89% | 0.75% |
| At least +20% | 88.59% | 51.58% | 46.92% | 11.63% |

## Interpretation

LightGBM fits training labels much more strongly than the recorded GRU winner,
but that improvement does not transfer proportionally. Validation macro-F1 .3573
is below the earlier GRU winner's .3684; accuracy is similar (61.51% versus 61.06%).
LightGBM active validation CE 1.14481 is slightly lower than GRU 1.15705. Moderate
gain recall is .75% and large-gain recall 11.63%, versus GRU 2.38% and 16.83%.
These are descriptive same-cohort comparisons: LightGBM has 10 additional inputs
and different fitting machinery, so the difference cannot isolate architecture.
The GRU was selected on this reused validation set; the tree was a fixed fit.

There is substantial train/validation separation, consistent with overfitting
and/or date/cohort differences. No single cause is established. This result does
not prove insufficient data, unlearnable targets, calibrated probabilities, or
profitable execution. No model has been promoted.

## Artifacts and verification

[Full result](../../../alpha/generated/lightgbm_fixed_20261001_v1/result.json),
[protocol and features](../../../alpha/generated/lightgbm_fixed_20261001_v1/protocol.json),
[coin list](../../../alpha/generated/lightgbm_fixed_20261001_v1/coins.json),
[model](../../../alpha/generated/lightgbm_fixed_20261001_v1/model.txt), and
[feature importance](../../../alpha/generated/lightgbm_fixed_20261001_v1/feature_importance.json).
Feature importance is descriptive and was not used for selection.

Input hashes recorded, counts/transaction boundaries checked, model save/reload
predictions matched to 1e-12. Independent brute-force rolling-window test passed,
including prefix invariance and same-second ordering; additional embedded checks
cover transaction counts, quiet windows and young return anchors.
Runner: [fixed_trial.py](../../../alpha/lightgbm/fixed_trial.py). Existing environments were reused without
package installation. Torch preparation and LightGBM fitting ran in separate
existing environments. No further fit is scheduled.
