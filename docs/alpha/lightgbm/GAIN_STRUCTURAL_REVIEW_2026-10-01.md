# Gain-focused structural review — October 1, 2026

User steering: minority gain recognition is central. Do not confuse improvement in
ordinary multiclass probability loss with meeting that objective. Current bounded
CE experiments remain controls, not the chosen successor. Reserved labels are held
by structural_review_hold.json while the successor protocol is specified.

## Measured evidence

Full 1,400-coin control, exposed 400-coin validation, active equal-coin weights:
moderate-gain F1 .0224, precision .2769, recall .0117; large-gain F1 .1471,
precision .4035, recall .0899. Actual crash share .5952, argmax crash share .8408.
Large gains occur .1267, moderate gains .0651. These are not ultra-rare labels.

Diagnostic one-vs-rest threshold sweeps on existing scores:
large-gain best validation F1 .3096 at precision .2313, recall .4683. Maximum
recall with >=50% precision and >=1% recall is .0308. Moderate-gain best F1 .2293
at precision .1567, recall .4272; no threshold attained >=30% precision with >=1%
recall. These sweeps are optimistic because the threshold was picked on these
same validation observations; no independent performance claim or adoption.
Gain AP: moderate .1467 vs frequency .0651; large .2515 vs .1267; combined >=5%
.3437 vs .1918. Some ranking signal exists, but its precision-recall tradeoff is
weak. Threshold choice and signal quality are separate problems.

## Standard approaches and how to test them here

1. Decision rule versus learning. Plot per-gain PR/F1-versus-threshold curves and
class confusion by day/age. Learn thresholds only from chronological inner
out-of-fold predictions; evaluate them frozen on later validation. Compare original
argmax on identical rows. Never select thresholds on training predictions or claim
exposed-validation maxima as independent validation.

2. Cost-sensitive learning. Existing multiclass objective penalizes each observation
equally (after coin/quiet weights), not each class equally. Screen ordinary versus
moderate train-frequency-derived gain weights, preserving per-coin mass. Choose
rounds and policies for gain recognition, not overall CE; retain CE/Brier/calibration
as probability-quality diagnostics. Class weighting changes probability semantics;
calibrate only on distinct chronological development data if probabilities are
required. Compare weighted multiclass versus binary one-vs-rest heads on identical
coins/rows/features, so objective changes are isolated from data changes. Old
single-day balancing/binary attempts did not solve transfer; do not present these
as already-proven fixes.

3. Task structure. Test a >=5% gain detector and separate moderate/large-gain heads,
then compare against five-way softmax. Gain/no-gain reduces competition between
similar gain classes; it does not automatically improve signal. Report moderate
and large recognition separately even if a combined detector looks better.
Original labels remain control; no silent target replacement. An eventual
conditional severity model must be evaluated end to end, including gating misses.

4. Measurement/label audit before stronger losses. Verify causal features, exact
five-minute endpoint lookup, transaction-end origins, stale marks/quiet coverage,
execution-side/size price effects, near-boundary labels, endpoint-versus-path
mismatch and concentration of gains in a few coins/days. Plot outcome distributions
conditional on age/activity and normalization missingness. Features cannot predict
information absent at origin. Extreme execution marks or ambiguous boundaries may
make the current target unreliable; target repairs require specific evidence and
must remain separate from immutable original caches. Focal loss is a later
controlled hypothesis, not a default fix: emphasizing hard examples can emphasize
bad labels. Avoid synthetic interpolation of correlated transaction histories.

5. Real transfer. Use chronological whole-coin development folds with full-history
embargo, natural prevalence on validation, and per-day/per-coin uncertainty.
Prevent repeated near-identical rows or one day's regime from masquerading as
independent evidence. Preserve existing 1,400/400 data; carve inner folds out of
training dates for objective/threshold experiments. Do not use reserved dates until
model, metric, policy and threshold are frozen. Improvement must recur across
later days rather than arise in one validation aggregate.

## Acceptance and next execution

Primary decision criterion must explicitly prioritize both gain classes. Report
per-gain F1, precision, recall, support and full PR curves. The user chose precision first, then expanding recall, while exploring the full
tradeoff. No numerical precision floor has been agreed. Report recall at 40%, 50%,
60% and 70% precision as research benchmarks, along with precision at fixed small
alert budgets, number of distinct coins/days contributing calls, and uncertainty.
These benchmarks are not profitability thresholds. Do not optimize gain F1 as
the sole primary criterion when it sacrifices the requested precision priority.
A final operating point must show meaningful coverage and later-day stability,
rather than a perfect rate from a handful of cherry-picked predictions.
A diagnostic candidate must show both gain-class behavior, not just overall accuracy
or a favorable combined score. Gains in detection do not establish profitability:
false-positive downside and realized return magnitudes remain relevant.

Next: finish current bounded controls; review causal/label diagnostics; specify
chronological inner-fold policy; run a small matched objective/task comparison on
350 development coins, then confirm promising changes on 1,400. Preserve all old
outputs. Release reserved hold only after writing the new frozen protocol.

## Primary sources

- scikit-learn separates probability estimation from decision rules and documents
threshold tuning with separate development data:
https://scikit-learn.org/stable/modules/classification_threshold.html
- LightGBM documents multiclass class weighting and warns of distorted class
probabilities, motivating separate calibration checks:
https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.LGBMClassifier.html
- scikit-learn precision-recall documentation describes the minority precision and
recall tradeoff and its class-frequency reference point:
https://scikit-learn.org/stable/modules/generated/sklearn.metrics.precision_recall_curve.html

These establish standard methods, not evidence of profitability in this corpus.
