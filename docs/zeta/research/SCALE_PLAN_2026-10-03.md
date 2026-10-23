# Zeta scaling experiment

User authorized October 3: scale training, comprehensive charts and feature
importance, ten-minute health pulses. No hyperparameter search or feature changes.
Run: alpha/generated/zeta_scale_20261003_v1.

Freeze 24 Zeta features, +20% before -10% within300s, original274 rounds/parameters.
Nested200/1000/5000 training coins Aug10–17 (25/125/625 per day). Original200
are retained as the first nested cohort. Further candidates follow original
outcome-blind stratified hash ordering. Same >=100 SOL opening-buy exclusion and
non-SOL exclusion. Unsupported decoding/data errors stop; never silently substitute.
Selection500coins Aug22–23 (250/day). Evaluation1000coins Aug25–28 (250/day),
excluding ALL400 coins in the previous endpoint validation cohort. This avoids
known inspected evaluation coins; not a claim of pristine data across all history.
Aug30–Sep2 reserved labels and old structural hold untouched.

Training: construct features from full first12h swaps, predict transaction ends
and60s quiet updates; up to1000 uniformly sampled active training rows per coin,
all quiet rows. Equal coin mass,80/20 active/quiet within training coin.
All headline evaluation ACTIVE/EQUAL-COIN. No raw-row headline replacement.
Per-size cutoff: maximum equal-coin recall at >=50% precision on selection,
at least20 calledcoins and both days; unattainability explicitly reported.
Freeze all three models/cutoffs before evaluation labels are prepared or opened.
More data does not mathematically eliminate data limitations or fixed-capacity limits.

Stages: freeze metadata; prepare200+selection; fit200; prepare1000; fit1000;
record measured runtime/memory/disk checkpoint; prepare5000; fit5000;
freeze selections; prepare evaluation; score/report all models. One locked
supervisor, resumable coin artifacts, separate .venv-rl preparation and .venv-ml
fitting/report runtimes (mixed OpenMP crash previously verified).
Local disk reserve10GiB; external archive Apple NTFS read-only; no raw writes.
No duplicate jobs, collector changes, old job restarts, paid APIs or deployment.

Report: per-class precision/recall/F1, accuracy, balanced accuracy, macroF1,
confusions, probability loss and train-frequency baseline reduction, Brier, AP,
ROC/PR, calibration, score distributions by truth; data-size learning curves,
boosting-round train/selection loss curves (descriptive, no round reselection),
day/age slices, paired coin-bootstrap intervals, runtime/resource curves.
Feature diagnostics: gain, gain share, split counts, average gain/split across
sizes; distributions, missingness, weighted correlation, train-defined feature
bins versus observed outcomes. These are not causal importance; no feature ablation
or parameter-complexity sweep in this frozen-settings scaling experiment.
Pink/purple plots. Independently verify metrics and visually inspect plots before
completion. Save reporting code and all outputs, then pause heartbeat.

## October 4 authorized archive exclusion

After repeated I/O errors, the user approved replacing candidates requiring
August 27 shard p010 with the next eligible same-day candidates in the original
ordering. All 53 affected candidate mints are recorded in
`../generated/zeta_scale_20261003_v1/authorized_shard_exclusion.json`.
Other nine August 27 manifests and initial shard bytes read successfully; this
is not full surface verification. Keep 250 coins per day, all frozen models and
cutoffs, and all other exclusions. This explicit exception supersedes the prior
no-substitution rule for this shard only. Report the resulting coverage limitation.

October 4 follow-up authorization: any evaluation shard with OS I/O error errno 5 may be excluded automatically, with affected candidates logged and replacements taken in original same-day order. Covers manifest/index and payload reads; unidentified payload failures exclude only the affected coin. No silent day substitution or reserved-label access. If a day cannot supply 250 eligible coins, stop and report. Other integrity/decoder errors remain fail-closed.

Completed October 4: all 6,500 coins prepared, three frozen models evaluated, independent metrics verified, 16 plots visually inspected. See run REPORT.md and master design section 60.
