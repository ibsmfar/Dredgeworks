# Frozen upside-probability audit

The GRU's validation upside ranking did not transfer reliably to the reused test
cohort. Its advantage across all five buckets does not establish good upside
probabilities. The nonrecurrent comparator performed better on this narrower test.

## Protocol

Replayed the saved quiet-aware GRU and MLP on 50 validation coins and 50 test coins.
No training, calibration fitting, cross-validation, hyperparameter tuning, or trading
threshold optimization. Raw-file hashes, prepared-input audits, and checkpoint
contracts were checked. Checkpoint hashes remained unchanged. All 50 unit tests passed.

Target: recorded five-minute return >=20%, versus all other outcomes. Each coin has
equal total weight within the active or quiet group. An active origin follows a real
swap transaction; quiet origins occur after 60 seconds without swaps and every
additional quiet minute. A real swap resets the timer and takes precedence at a
coincident tick. These are observation types, not inferred market regimes. The
training loss allocates 80% to active and 20% to quiet observations within a coin
when both are present; this audit reports them separately.

## Active observations

Test: 202,701 scored origins, including 37,878 upside labels, across 50 coins.
The equal-coin upside frequency is 11.97%; this differs from the raw pooled rate.

| Measure | GRU | Nonrecurrent MLP | Training-frequency constant |
|---|---:|---:|---:|
| Validation ROC AUC | .6692 | .6271 | .5000 |
| Test ROC AUC | .5006 | .5893 | .5000 |
| Test average precision | .1627 | .1948 | .1197 |
| Test binary Brier, lower better | .10691 | .10420 | .10544 |
| Test binary log loss, lower better | .37192 | .36090 | .36668 |
| Test mean predicted upside probability | 13.89% | 12.50% | 12.90% |

ROC AUC measures ranking across positive/negative examples, not classification
accuracy. Average precision emphasizes the high-scoring end; its constant-score
reference equals the positive frequency. Brier and log loss score the probabilities
themselves. The GRU has some high-end enrichment but no broad test ranking advantage
by ROC AUC and no overall upside probability-loss advantage over the constant.

### GRU calibration on active test origins

| Predicted probability range | Mean forecast | Observed upside frequency | Raw origins | Coins |
|---|---:|---:|---:|---:|
| 0–5% | 3.90% | .51% | 2,688 | 46 |
| 5–10% | 7.27% | 15.98% | 7,451 | 48 |
| 10–15% | 13.22% | 15.15% | 25,331 | 50 |
| 15–20% | 16.98% | 10.12% | 167,185 | 49 |
| 20–30% | 22.74% | 63.22% | 42 | 11 |
| 30–50% | 31.22% | 100% | 4 | 2 |

Ranges are lower-inclusive and upper-exclusive. Frequencies retain the original
equal-coin row weights within each bin; they are not pooled raw-count ratios.
Higher scores do not consistently mean higher observed upside. The extreme bins
are too sparse to support a reliable high-confidence claim. Binned absolute
calibration error is 5.53 percentage points for GRU versus 2.46 for MLP. A constant
can have small calibration error while providing no ranking information.

The validation-score 90th percentile was fixed before examining test outcomes:
GRU 18.58%, MLP 16.07%. Applying those descriptive cutoffs on test selected 2.56%
and 2.13% of equal-coin observation weight respectively. Observed upside frequencies
were 26.73% and 34.35%, versus 11.97% overall. GRU selected 11,641 overlapping
origins across 24 coins; MLP 237 across 43 coins. These are not independent trades.
This is a ranking diagnostic, not a proposed entry rule. The groups capture only
5.71% and 6.12% of weighted upside labels respectively.

A paired 2,000-draw coin bootstrap gives MLP-minus-GRU Brier difference
−.00271 (95% percentile interval −.00523 to −.00021); constant-minus-GRU
−.00147 (−.00384 to +.00087). Negative means GRU is worse. These intervals
resample coins, not dates, and do not cover date-level dependence or model-seed
uncertainty.

## Quiet observations

Test has 31,374 origins and 80 upside labels. Equal-coin upside frequency .248%,
versus GRU mean forecast 1.111% and MLP .882%. GRU ROC AUC .8248 indicates ranking
information but its Brier .002660 is worse than the constant .002511; MLP .002539.
Rare-event ranking and calibrated probabilities are different. Quiet results must
not be used to imply active-market upside performance.

## Limits and artifacts

This is exploratory reuse of an already examined test set, not a fresh test.
Validation and test each cover one graduation date. Predictions overlap heavily;
pooled ranking can partly reflect differences between coins rather than timing
within a coin. Last-recorded prices are marks, not guaranteed executable quotes.
No transaction costs, return magnitudes within buckets, execution, or PnL were
evaluated. The models differ in capacity as well as recurrence.

Code: `alpha/gru/probability_audit.py`; tests: `test_probability_audit.py`.
Outputs: `alpha/generated/quiet_probability_audit_20260930_v1/` containing
`protocol.json`, `report.json` (including per-coin metrics), and `status.json`.
Source checkpoints remain in `alpha/generated/quiet_20260929_v1/`.
