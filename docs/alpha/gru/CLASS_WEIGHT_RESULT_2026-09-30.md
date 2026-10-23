# Moderate class weighting: completed comparison

**This treatment did not resolve minority-class recognition and worsened probability quality.**
The model still overwhelmingly picked crash or flat, with some predictions shifted
into moderate loss. No model was promoted, and the original weights are preserved.

Protocol: [CLASS_WEIGHT_EXPERIMENT.md](CLASS_WEIGHT_EXPERIMENT.md).
One fresh same-seed GRU used bounded inverse-square-root class weighting estimated
from the 100 training coins. Equal coin influence and 80/20 active/quiet influence
were preserved. Features, rolling five-minute endpoint labels, sequences, optimizer,
initialization, shuffling, and checkpoint-selection rule were unchanged.

Training stopped after 18 epochs, selecting epoch 13 by natural-frequency validation
probability loss. The saved ordinary-loss control selected epoch 18 of 23 in its
original run. The same stopping policy need not choose the same epoch. Both models
were frozen for evaluation. The control's previous test report reproduced exactly,
its checkpoint hash stayed unchanged, and all 55 unit tests passed. No CV, barrier
target, path audit, recalibration, or execution experiment was performed.

## Active observations on the reused 50-coin evaluation set

| Measure | Ordinary | Class-weighted |
|---|---:|---:|
| Accuracy | 62.43% | 60.47% |
| Macro-F1 | .2640 | .2526 |
| Balanced accuracy | 28.99% | 26.63% |
| Cross-entropy (lower better) | 1.1594 | 1.2559 |
| Brier error (lower better) | .5690 | .6212 |
| +20% recall, equal-coin weighting | .191% | .540% |
| +20% precision, equal-coin weighting | 72.37% | 48.30% |
| +20% raw predictions | 4 | 119 |
| Correct / false +20% raw predictions | 3 / 1 | 9 / 110 |

Raw counts are not equal-coin-weighted and overlapping forecasts are not independent
trades. The large discrepancy between weighted precision and the raw ratio is an
important concentration warning, not an arithmetic error. The original 72% precision
rests on only four raw predictions and is not a reliable positive result.

## Every class

Equal-coin-weighted active precision / recall / F1:

| Actual class | Ordinary | Class-weighted |
|---|---:|---:|
| Below -20% | 61.71 / 99.03 / 76.04% | 61.45 / 98.99 / 75.83% |
| -20% to -5% | 33.38 / .31 / .61% | 17.59 / 6.45 / 9.43% |
| -5% to +5% | 69.65 / 45.43 / 54.99% | 75.81 / 27.16 / 40.00% |
| +5% to +20% | 0 / 0 / 0% | 0 / 0 / 0% |
| At least +20% | 72.37 / .19 / .38% | 48.30 / .54 / 1.07% |

Undefined precision for never-predicted classes is shown as zero. Moderate-loss
recall increased, but precision fell; flat recall fell substantially. Neither model
ever chose moderate gain as its highest-probability class. Large-gain recall remained
below 1%. These changes did not improve balanced accuracy or macro-F1.

## Probability quality

Mean active predicted +20% probability rose from 13.89% to 20.18%, while the observed
equal-coin rate stayed 11.97%. Upside ROC AUC fell .5006 to .4908; average precision
fell .1627 to .1410. Binary Brier worsened .10691 to .11426, and binary log loss
worsened .37192 to .39364. Binned absolute calibration error rose from 5.53 to 8.83
percentage points. Increased optimism was not matched by better upside ranking.

Natural-frequency validation all-class error also worsened (.9773 to 1.0342).
Quiet evaluation cross-entropy worsened .20285 to .23522 and Brier .08186 to .09797.
The conclusion is not being driven only by top-choice accuracy.

## Interpretation and limitations

This specific moderate weighting treatment is not an improvement. It does not show
that every weighting strength, selection criterion, or imbalance method will fail.
One seed, one training date, and reused validation/evaluation cohorts do not settle
model capacity, optimization, feature signal, or transfer across dates. This run
does not establish the cause of the remaining prediction collapse or profitability.
Further changes need a separately chosen experiment, not an automatic stronger
weighting sweep on these test results.

## Artifacts

Run: `alpha/generated/class_weighted_20260930_v1/`.
Protocol, preparation audits, status, weighted best/latest checkpoints and history,
both models' full validation/test reports, per-class statistics, raw confusion
counts, per-coin probability diagnostics and calibration bins are preserved there.

![Recognition comparison](../../../alpha/generated/class_weighted_20260930_v1/class_recognition.png)

![Confusion comparison](../../../alpha/generated/class_weighted_20260930_v1/confusion_comparison.png)
