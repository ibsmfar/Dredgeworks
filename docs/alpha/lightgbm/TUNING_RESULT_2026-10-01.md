# LightGBM tuning result — October 1, 2026

Completed 21 of 24 predeclared configurations in 622 seconds. The ten-minute
soft budget stopped new fits; the in-progress fit and final scoring finished.
All results preserved; no fit is running or automatically scheduled.

## Result

Selection by active equal-coin validation cross-entropy chose trial 16, with 221
boosting rounds: learning rate .02, 15 leaves, depth 5, minimum 1,000 rows per leaf,
row/feature sampling .9, L1 5, L2 1. Same seed 7 and two CPU threads. Smaller learning
rate, larger minimum leaves, and early stopping reduced fitting strength; the
experiment changed multiple settings and does not isolate their causal effects.

| Active metric | Fixed train | Tuned train | Fixed validation | Tuned validation |
|---|---:|---:|---:|---:|
| Probability loss (CE, lower better) | 0.692483 | 0.893207 | 1.144813 | 1.114740 |
| Brier (lower better) | 0.337635 | 0.441158 | 0.555247 | 0.548433 |
| Macro-F1 | 0.634233 | 0.442914 | 0.357272 | 0.322547 |
| Accuracy | 0.754680 | 0.662033 | 0.615089 | 0.612158 |
| Balanced accuracy | 0.577235 | 0.416316 | 0.362033 | 0.341952 |

Validation CE improved 2.63% relative to the fixed model and 17.52% relative to
the training-frequency baseline (1.351607). No candidate exceeded the saved fixed
model's .357272 validation macro-F1. The smaller train/validation gap accompanies
weaker training fit, not a demonstration that useful context has been recovered.

| Bucket | Fixed validation precision | Tuned precision | Fixed validation recall | Tuned recall |
|---|---:|---:|---:|---:|
| Below -20% | 63.467% | 61.893% | 95.000% | 97.591% |
| -20% to -5% | 35.024% | 37.329% | 14.408% | 10.868% |
| -5% to +5% | 65.259% | 64.515% | 59.227% | 58.564% |
| +5% to +20% | 8.893% | 2.129% | 0.751% | 0.040% |
| At least +20% | 46.917% | 46.393% | 11.632% | 3.913% |

The selected model predicts the crash bucket on 81.01% of active validation
examples, versus 76.91% fixed and 51.38% actual. Moderate-gain recall drops from
.75% to .04%; large-gain recall from 11.63% to 3.91%. Probability assignments can
improve while the most-probable bucket and its F1 get worse. Selection optimized
CE; it did not optimize balanced class recognition. This is a modest probability
quality improvement, not a fix for upside classification or an automatic promotion.
Both original and selected models remain available.

## Scope and limitations

Same 21 inputs including age since graduation, frozen 100/50 coins, five-minute
labels, training weights, and causal rolling-feature implementation. No feature
selection, class weighting, probability calibration, test-cohort scoring, or new
data. Early stopping used 50 rounds without active validation CE improvement,
with at most 600 boosting rounds. The saved fixed 300-round model was eligible
for selection; baseline recipe with early stopping was also tried as candidate 1.
The other configurations were frozen before fitting. Search is bounded, not an
exhaustive optimum or a controlled one-knob diagnosis.

This validation cohort has been repeatedly inspected and now selects both
parameters and stopping round. Its reported gains are selection-exposed and may
not transfer to fresh coins/dates. No fresh test evidence or profitable execution
has been established. No follow-up search or change to selection criteria was run.

## Artifacts and verification

[Full result](../../../alpha/generated/lightgbm_tuning_20261001_v1/result.json),
[ranking](../../../alpha/generated/lightgbm_tuning_20261001_v1/ranking.json),
[protocol/configurations](../../../alpha/generated/lightgbm_tuning_20261001_v1/protocol.json),
[selected model](../../../alpha/generated/lightgbm_tuning_20261001_v1/best.txt),
[status](../../../alpha/generated/lightgbm_tuning_20261001_v1/status.json),
and [runner](../../../alpha/lightgbm/tune.py). Each completed trial saves its model, metrics, and history.

Verified frozen input hashes, deterministic unique configurations, feasible
leaf/depth combinations, equal-coin selection weights, custom stopping score
agreement with final reported CE, and selected model save/reload prediction
agreement to 1e-12. Existing causal rolling-feature checks passed. Original
fixed-baseline artifacts and raw data were not modified.
