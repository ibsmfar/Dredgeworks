# Controlled class-weighting comparison

Approved September 30, 2026. Status is recorded in the generated run directory;
this protocol is not a claim of completed training or improved performance.

## Fixed question and control

Keep the rolling five-minute endpoint-return buckets, inputs, complete sequences,
quiet observations, original 100/50/50 chronological coin split, opening filter,
architecture, seed 7, Adam .001, one update per coin, clipping, chunk boundaries,
and epoch shuffling unchanged. No barrier target or path audit is part of this run.
Intervals overlap; observations are not independent trades.

The saved ordinary-loss GRU is the control. Its core implementation hashes, source
manifest hash, raw-file hashes, and per-coin preparation audits must match. Frozen
test replay must reproduce its original report exactly. There is no reason to
spend another full fit recreating that already saved control. The new weighted
model starts from the same fresh initialization, not from control weights.

## Single treatment, chosen before fitting

Compute each class frequency from training data under the existing equal-coin,
80% active / 20% quiet objective. For class c, set:

`factor[c] = clamp(sqrt(0.2 / frequency[c]), minimum=0.5, maximum=2)`.

This is a moderate, bounded inverse-square-root weighting candidate, not full
class balancing or a claimed optimum. Within every coin, multiply each eligible
row's loss weight by its class factor, then separately normalize the active and
quiet groups back to their original total weights. Equal coin mass and the 80/20
split remain unchanged. If only one group is present it keeps total mass one.
Masked labels stay masked. Class factors never enter features or inference.
No swaps are duplicated, omitted, reordered, or isolated from preceding context.

The group normalization means factors express relative influence within a group;
they do not guarantee equal final class mass or multiply every coin's errors by
the same absolute amount. A single-class coin retains its original weights.

## Selection and evaluation

Reuse the exact original fitter: select minimum natural-frequency validation
80/20 cross-entropy, patience five, significant improvement .001, cap 100 epochs.
Validation and test rows are NOT class-reweighted. Number of epochs may differ
because the unchanged stopping rule responds to the new training trajectory.

After selection, report ordinary versus weighted models on validation and the
reused test set: per-class precision/recall/F1, macro-F1, balanced accuracy, raw
and equal-coin confusion matrices, all-class cross-entropy/Brier, and +20% binary
probability scores, ranking and calibration. Active and quiet are separate.
No probability correction, fitted recalibration, decision-threshold search, or
execution rules are added. Class weighting may trade probability calibration
for class recognition; increased upside predictions alone are not success.

This is one seed and one training treatment, not cross-validation or a parameter
search. Test coins have been used before, so results remain exploratory. A
negative result would only reject this specific bounded weighting treatment,
not establish that all class weighting fails or that the data lacks signal.

Runner: `alpha/gru/class_weight_trial.py` (requires `--execute`).
Tests: `alpha/gru/test_class_weight_trial.py`.
Artifacts: `alpha/generated/class_weighted_20260930_v1/`.
