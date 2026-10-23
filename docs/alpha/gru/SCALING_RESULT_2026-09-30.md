# Scaling-only GRU comparison: completed

**Mixed, modest changes—not a fix for upside recognition.** Evaluation macro-F1
improved slightly, but validation macro-F1 worsened and overall evaluation
probability quality was almost unchanged. No model was promoted automatically.

## What changed

After existing transforms, nine continuous inputs were standardized with training-only
weighted mean and population standard deviation. Buy direction and is-trade flags
were unchanged. Fitting respected equal coin influence and 80/20 active/quiet mass;
no class weighting. No training channel required the low-variance floor. Weighted
standardized training means and variances were verified numerically. Features and
five-minute endpoint targets were unchanged, with complete sequential context.

The same original fitter, seed, GRU32 architecture, Adam .001, chunking, shuffling
and validation selection/stopping policy were used. The control is the saved ordinary
model, not the class-weighted experiment. It reproduced its original test report
exactly and its checkpoint hash remained unchanged. Sixty unit tests passed.

The new run stopped after 15 epochs and selected epoch 15 (validation CE .999617).
The tiny improvement over epoch 10 was less than the fixed .001 significant-improvement
threshold, so it saved a new numerical minimum without resetting patience. This is
the same selection/stopping behavior as the control, not a changed stopping rule.
The control selected epoch 18 of 23, validation CE .977279.

## Active evaluation: reused 50-coin cohort

All following percentages use equal coin mass unless explicitly labeled raw counts.

| Metric | Existing transforms | Plus standardization |
|---|---:|---:|
| Macro-F1 | .2640 | .2863 |
| Balanced accuracy | 28.99% | 30.00% |
| Accuracy | 62.43% | 62.96% |
| Cross-entropy, lower better | 1.15943 | 1.16173 |
| Brier error, lower better | .56897 | .56995 |

| Class | Original precision / recall / F1 (%) | Standardized precision / recall / F1 (%) |
|---|---:|---:|
| Below -20% | 61.71 / 99.03 / 76.04 | 62.26 / 99.00 / 76.45 |
| -20% to -5% | 33.38 / .31 / .61 | 30.78 / 3.77 / 6.71 |
| -5% to +5% | 69.65 / 45.43 / 54.99 | 77.61 / 46.11 / 57.85 |
| +5% to +20% | 0 / 0 / 0 | 20.31 / .53 / 1.04 |
| At least +20% | 72.37 / .19 / .38 | 21.18 / .57 / 1.11 |

Undefined precision for no predictions is shown as zero. The new model occasionally
chooses moderate gain, unlike the control, but catches below 1% of either gain class.
Raw +20% top-choice counts were 4 predictions (3 correct / 1 false) for the control,
versus 15 (7 correct / 8 false) standardized. Raw ratios differ from equal-coin
precision, and these few overlapping observations are not independent trades.

## Upside probability quality

| Active evaluation measure for >=20% | Original | Standardized |
|---|---:|---:|
| Mean probability | 13.89% | 14.41% |
| Observed rate | 11.97% | 11.97% |
| Binary Brier, lower better | .10691 | .10573 |
| Binary log loss, lower better | .37192 | .36594 |
| ROC AUC | .5006 | .5375 |
| Average precision | .1627 | .1488 |
| Binned calibration error | 5.53 percentage points | 3.58 percentage points |

Upside ranking is mixed: ROC AUC improved but average precision worsened. A reduction
in binned calibration error alone is not evidence of useful discrimination.

## Validation and quiet results matter too

Active validation macro-F1 fell .3148 to .2972; balanced accuracy fell 33.80% to
32.35%. Its all-class CE worsened 1.14105 to 1.16731; upside ROC AUC fell .6692 to
.6042 and average precision fell .3154 to .2091. Therefore evaluation macro-F1 gains
are not a consistent improvement across both held-out dates.

Quiet evaluation CE improved .20285 to .19977 and Brier .08186 to .08005. Overall
80/20 evaluation CE was .96811 versus .96933, essentially unchanged and slightly
worse numerically. Quiet validation CE worsened .32220 to .32886.

## Interpretation and preservation

The omitted standardization was worth checking, but this one run does not establish
it as the main cause of weak predictions. Small changes on reused cohorts and one
seed do not justify broad claims. There was no CV, architecture search, tuned class
weighting, fitted probability calibration, barrier target, path audit, or trading.
Neither model is production-ready. Further tuning is a separate decision.

Run directory: `alpha/generated/scaling_20260930_v1/`.
`standardizer.json` records means, scales, feature order, fitting policy and training
mints. Final best/latest checkpoints embed that scaler with schema
`alpha-quiet-v1-standardized-eleven-features`; old unstandardized loaders reject them.
`load_scaled` reloads the model and required upstream scaler; reload was verified.
The scaler must be applied once to already-prepared inputs, including quiet updates.

Protocol, input checks, history, status, raw/per-coin confusion matrices, probabilities,
and full validation/test results remain in that directory. Source:
[scaling_trial.py](../../../alpha/gru/scaling_trial.py); protocol: [SCALING_EXPERIMENT.md](SCALING_EXPERIMENT.md).

![Class recognition](../../../alpha/generated/scaling_20260930_v1/class_recognition.png)

![Learning and probability quality](../../../alpha/generated/scaling_20260930_v1/learning_comparison.png)
