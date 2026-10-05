# Multi day LightGBM experiment October 1 2026

Authorized by the user after mounting the archive. The nine supplied student PDFs
are examples of reporting statistics and graphs only. Their model choices,
interpretations, prose and conclusions are not used. Their reporting inventory is
saved in the run's paper_review directory.

## Frozen population and target

Development: 100 eligible coins per day Aug 10–23 (1,400), validation 100/day
Aug 25–28 (400), reserved evaluation 100/day Aug 30–Sep 2 (400). Use archive
America/Toronto graduation dates and intervening gap days; verify no histories or
five-minute labels cross into the next split. Deterministic hash ordering within
four-hour graduation strata, interleaved to spread each daily sample over the day.
Opening-buy >=100 SOL gate and unsupported non-SOL exclusion unchanged. Do not
select by outcomes, activity, price or survival; data errors stop preparation.
Freeze full ordered candidate lists before any fitting. Reserved labels are not
prepared or loaded until the model/feature/round selection file is saved.

Process each coin's full verified first-12-hour primary-pool history, including
quiet observations. Five existing endpoint return buckets unchanged, held positive
execution prices, no zero-price padding. Sample up to 1,000 eligible active rows
uniformly per training coin after constructing features from all raw observations;
retain quiet rows. Preserve equal coin mass and 80/20 active/quiet loss mass. Full
eligible validation/evaluation observations are scored. Training sampling is an
approximation to the full equal-coin event loss, not independent-example evidence.
Uniform nested training cohorts: 100, 350, 700, 1,400 over all training dates. Compare
100 coins from one training date with 100 spread across dates as a diversity probe.

## Controlled experiments and selection

Retain the 21-feature fixed LightGBM control. Add a context block containing current
transaction size relative to prior mean size over 120 seconds, 30-second volume
rate relative to the earlier non-overlapping 120 seconds, matching transaction-rate
ratio, and a missing-baseline indicator. Current transaction is excluded from its
size baseline. Undefined ratios stay missing. Separately add current transaction
size relative to the preceding observed quote reserve. No ownership inputs.
Ablate cumulative volume and reserves individually. Compare 20% versus 5% quiet
training mass without dropping quiet history. These are hypotheses, not adopted
production choices. Preserve original feature representations and model artifacts.

Data-size learning curves use fixed parameters. Controlled complexity curves vary
one knob at a time on the 350-coin screen: depth (fixed leaf cap), minimum leaf
samples, L2, and learning rate. Save train/validation learning trajectories through
boosting rounds, including later rounds, so overfitting can be observed rather than
hidden by early stopping. Screen feature variants on 350 coins; confirm context
variants on 1,400. Confirm at most two promising parameter settings on 1,400.
All choices are by active equal-coin validation probability loss; macro-F1, accuracy,
precision, recall, ranking and calibration are diagnostics. No post-hoc metric switch.
Final selection is among full 1,400-coin fits, including fixed control. Freeze model
and feature columns before preparing reserved evaluation. Score it once.

## Reporting

Save raw probabilities and truths, per-coin/per-day/per-age results, class support,
precision/recall/F1, one-vs-rest class accuracy (labeled separately), overall accuracy,
macro/weighted F1, balanced accuracy, CE/Brier, ROC AUC/AP and train-frequency
baselines. Include raw counts and equal-coin confusion matrices, row-normalized
confusion matrices, predicted/actual class mix, probability histograms, reliability
curves, ROC/PR curves, learning curves by sample size and boosting round, one-knob
complexity curves, train/validation gaps, runtime and feature importance. Use pink
and purple. Uncertainty is clustered by coin/day; overlapping origins are not
independent trades. Show day ranges rather than misleading row-level error bars.

Report record/label coverage, zero-output handling, price-direction/size diagnostics,
endpoint-versus-recorded-path mismatch and cohort eligibility exclusions. Do not
change target or discard young/dead-tail observations based on these diagnostics.
AUC differences or turning points are descriptive, not proof of a unique cause.
Historical models/test cohorts have been inspected; this later evaluation is reserved
from this experiment, not claimed pristine across every historical project.

## Execution and health

Run folder alpha/generated/multiday_lightgbm_20261001_v1. One supervisor owns a
nonblocking lock; resumable per-coin numeric caches and stage outputs prevent
restarting completed work. Only mounted archive reads; raw bytes remain unchanged.
Metadata-only shard indexes skip payload bytes; every selected page is checksum
verified when decoded. This does not rehash all unselected archive payloads.
Existing collectors and old jobs remain untouched. Local reserve 10 GiB; fail
explicitly on unavailable drive or insufficient space. Two CPU threads per fit.
Heartbeat alpha-multi-day-lightgbm-health-check checks every ten minutes, posts a
brief health pulse, and can continue the approved workflow without duplicate jobs.
On verified completion pause it. Routine implementation repairs are authorized;
no target/cohort changes, trading, paid APIs or legacy restarts.

### Resume and verification commands

From repository root, inspect `supervisor.json`, `data_status.json` and stage logs.
Run `python3 -m alpha.lightgbm.multiday_health` to save a read-only health snapshot.
If the supervisor process is absent, resume with
`python3 -u -m alpha.lightgbm.multiday_supervisor`; its file lock rejects duplicates.
Do not remove stage `.done` markers or caches to resume. A failed stage is not
complete. Investigate its log, make only documented routine repairs, then resume.
The initial managed session is 78131; use process/status evidence before any restart.
On report completion, inspect actual graphs and metric invariants, record final
results in Alpha context, and pause the heartbeat. Synthetic rendering smoke tests
are stored outside the run and must never be presented as cohort results.

### Observed decoder repair

Preparation stopped at 469 coins on Aug 14: a direct transfer of one raw base unit
(0.000001 token) into the pool had no swap event. The conservative guard confused
a verified donation with an unexplained swap. A narrow, audited classifier now
requires one parsed SPL transfer, no CPI or extra instructions, an external sender,
pool destination, exactly reconciled base-token balance deltas and no other token
balance changes. It records the donation as a non-swap without fabricating price
or volume. Unsupported transactions still fail. Incident and repair evidence saved
in the run folder; acceptance/rejection checks passed. Existing 469 caches retained.

### User steering: minority gain recognition

The user now explicitly prioritizes recognizing gain classes and requests standard
industry approaches to structural diagnosis. Existing bounded CE fits may finish as
control evidence. `structural_review_hold.json` prohibits reserved-label preparation
until a gain-focused objective, decision rule and evaluation protocol are adopted.
Do not remove this hold to resume the old CE-selected test. Investigate existing
validation PR curves, train-derived class costs, gain-focused binary/ordinal tasks
and causal target/feature audits. Threshold sweeps on exposed validation are only
diagnostic; policy choices require chronological inner development splits and then
held-out validation before reserved evaluation.

### Validation reporting while reserved evaluation is held

The user explicitly requests the graphs despite weak validation and the test hold.
Run `.venv-ml/bin/python -m alpha.lightgbm.validation_report` after new control fits
finish to refresh VALIDATION_REPORT.md and seven validation plots, without any raw
archive access or reserved labels. Control fitting may finish its last confirmations.
Final-test reporting remains separate. Do not withhold development graphs until the
held-out-test hold is released.
