# LightGBM diagnosis — October 1, 2026

User requested investigation after disappointing tuning. Frozen prediction audits
and three fixed follow-up fits completed in about 108 seconds; a separate age-slice
replay took about five seconds. No test coins, acquisition, hyperparameter search,
or production/trading changes. Same input/label hashes and 100/50 cohort. This is
exploratory analysis on repeatedly exposed validation data, not fresh confirmation.

## Finding 1: rare-bucket argmax understates the retained ranking signal

The tuned model's active validation >=20% probability ranking has ROC AUC .6546
and average precision .2605, against prevalence .1391. Its highest-scoring 10% of
active equal-coin mass contains 29.61% >=20% outcomes, versus 13.91% overall.
Yet argmax recall is only 3.91%. It often gives upside higher probability than
elsewhere without making upside more probable than the crash bucket.

This is modest discrimination, not excellent forecasts. The top-decile calculation
is retrospective ranking, not a live threshold, independent trades, or executable
win rate. Binary upside probability loss can improve while rare-class argmax recall
falls. Therefore prior reports of weak top-bucket gain recall did not establish
absence of all useful upside information.

Two fixed train-frequency decision adjustments were evaluated on frozen probabilities:
divide class probabilities by square-root train class frequency or train frequency,
then take argmax. Frequencies are group-specific (active/quiet) and train-only;
no validation-fit threshold was used. These are classification decision rules;
renormalized scores are not calibrated market probabilities.

| Rule | Validation F1 | Moderate recall | Large recall | Large precision |
|---|---:|---:|---:|---:|
| Fixed ordinary argmax | 0.3573 | 0.75% | 11.63% | 46.92% |
| fixed_prior_power_0.5 | 0.3863 | 5.97% | 20.48% | 28.56% |
| fixed_prior_power_1.0 | 0.3911 | 16.56% | 30.37% | 24.86% |
| tuned_prior_power_0.5 | 0.3653 | 2.87% | 11.16% | 30.76% |
| tuned_prior_power_1.0 | 0.3842 | 15.94% | 31.31% | 23.50% |

Improved recall comes with more false positives. No rule has been promoted; these
figures show a loss/decision mismatch rather than a repaired forecasting model.

## Finding 2: unseen-coin/date transfer remains a separate bottleneck

Fixed-model large-gain ranking AUC falls .9442 training to .6371 validation;
average precision falls .8097 to .2735. Even without demanding a winning bucket,
training signal transfers poorly. Train and validation are different coins on
August 4 and August 8; date effects versus coin effects are confounded. Class
base rates alone are similar, and feature-mean shifts were modest (largest absolute
standardized shift .185), but neither observation rules out conditional/regime shifts.
These results do not prove lack of data or a specific missing feature.

Three predeclared fixed fits test limited hypotheses:

| Fit | Train F1 | Validation F1 | Validation CE | Moderate recall | Large recall |
|---|---:|---:|---:|---:|---:|
| balanced | 0.6709 | 0.3848 | 1.1540 | 3.35% | 19.11% |
| recent_context | 0.5727 | 0.3307 | 1.1760 | 1.42% | 11.12% |

Balanced fit: square-root inverse class-frequency factors clipped [.5,2], derived
from training separately by active/quiet group. Re-normalization preserves each
coin's original active/quiet mass. Same 300-round baseline settings. It improves
F1 but worsens CE and still generalizes poorly; changed probabilities are not
calibrated estimates of natural class prevalence.

Recent-context fit: remove per-swap USD size, reserve USD, cumulative USD,
return since graduation, and inception drawdown; retain age, price freshness,
other GRU inputs and all ten rolling summaries (including rolling USD volume).
Same settings and weights. This specific ablation worsens validation; it does not
prove every old feature is necessary or every alternative feature set would fail.

A separate binary >=20% classifier, same baseline settings/features/weights,
has training/validation AUC .9281/.6328 and AP .7714/.2469. Removing competition
between five classes does not eliminate the transfer problem. Binary output was
a diagnostic, not an adopted replacement for five-bucket forecasting.

## Finding 3: coin age reveals where upside discrimination is weakest

Frozen fixed-model validation, active origins only. Each age slice gives equal
mass to coins with observations in that slice. Observations and available coins
vary by slice; comparisons are descriptive, not matched populations.

| Age since graduation | Coins | >=20% prevalence | >=20% AUC | Average precision |
|---|---:|---:|---:|---:|
| 0–5 minutes | 50 | 24.86% | 0.5493 | 0.3082 |
| 5–15 minutes | 50 | 11.91% | 0.6612 | 0.2046 |
| 15–60 minutes | 46 | 8.69% | 0.8070 | 0.3504 |
| 1–3 hours | 43 | 3.16% | 0.8698 | 0.1196 |
| 3–12 hours | 44 | 3.80% | 0.7990 | 0.1446 |

First-five-minute upside AUC .5493 is close to random ranking, while 15–60-minute
AUC is .8070. Early upside is frequent but hard for the current model to distinguish.
Higher later AUC does not establish profitability or a successful age filter.
Age already enters the model; merely adding age again is not the intervention.
Do not silently discard young coins or adopt an age-based trading policy.

## Practical conclusion and next hypothesis

More broad tuning is not justified by this run. Keep probability forecasts and
classification decision rules distinct. For continued research, inspect early-age
conditional features and train/validation behavior, and evaluate ranking as well as
argmax. A fixed train-derived rare-class decision rule can be used for balanced
classification diagnostics, but it does not improve the underlying ranking and
has a false-positive tradeoff. The full distribution remains the agreed forecast.
A fresh date/coin evaluation is needed before trusting selected improvements.
No further fitting, age filter, or trading policy is automatically scheduled.

Artifacts: [frozen audit](../../../alpha/generated/lightgbm_diagnosis_20261001_v1/frozen_audit.json),
[follow-up fits](../../../alpha/generated/lightgbm_diagnosis_20261001_v1/fits.json),
[binary diagnostic](../../../alpha/generated/lightgbm_diagnosis_20261001_v1/binary_large.json),
[age slices](../../../alpha/generated/lightgbm_diagnosis_20261001_v1/age_slices.json),
[feature shifts](../../../alpha/generated/lightgbm_diagnosis_20261001_v1/feature_shift.json),
[protocol](../../../alpha/generated/lightgbm_diagnosis_20261001_v1/protocol.json), and
[runner](../../../alpha/lightgbm/diagnose.py). Previous models and raw data are preserved.
