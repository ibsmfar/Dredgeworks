# Revisiting LightGBM — October 1, 2026

October 3 update: barrier-target/history experiments completed. Transaction
correction gave a small uncertain gain; adding broader history/activity/Bollinger
features did not clearly improve later precision-first results. Next agreed
direction is an independent dollar-volume-bar LightGBM model, preserving existing
models as controls. This is a decision, not a completed or launched experiment.
See sections 57–58 of `../ALPHA_STRATEGY_DESIGN_2026-09-16.md` and
`generated/barrier_history_20261002_v1/REPORT.md` for evidence and limitations.

## Decision and scope

Prioritize a simpler, inspectable LightGBM project; set the GRU aside for now.
Clean up causal input features, focus on five-minute return-bucket probabilities,
and explore a bounded hyperparameter search. This document records the direction;
the subsequent fixed baseline is now complete (see below); a subsequent bounded hyperparameter search has also completed (see below).
Spot-long research only. Forecast quality and executable trading profitability
remain separate questions.

## What motivates the pivot

The GRU learned some probability signal but struggled to distinguish gain buckets
on its own training histories. Its tiny-section memorization success was not
whole-coin success. The recent scaling, weighting, longer-backward-memory,
capacity, and recent-feature experiments did not produce a consistent fix.
The cause is unresolved; this pivot is a practical research choice rather than
proof that recurrent networks fail or that data volume alone is the problem.

The old LightGBM supplied useful out-of-sample signal using explicit rolling
context. Trees have no recurrent memory, but their inputs can summarize preceding
price, volume, activity, and market state. The GRU was asked to learn more of that
summarization itself. A fair architectural comparison has not been performed and
is not the selected next task.

## Historical reference, not a new baseline

The multi-day benchmark trained on August 4–13 (10 days, 5,025,505 rows), validated
on August 14–16, and tested on August 17–18. Overlapping rows are not independent
examples. Historical August 19–23 holdout status must be rechecked before reuse.

| Horizon | Constant test log loss | LightGBM test log loss | Bucket accuracy |
|---|---:|---:|---:|
| 1 minute | 1.28545 | 1.02224 | 55.31% |
| 2 minutes | 1.44862 | 1.15389 | 51.45% |
| 5 minutes | 1.64320 | 1.31207 | 47.87% |

Lower log loss is better. Three completed walk-forward folds also improved over
their probability baselines; the fourth saved fold is partial. No profitable
trading result follows from these metrics. Old buckets, cohorts, and weighting
are different from Alpha and must be inspected before choosing the new contract.

There were 105 features, largely multiple rolling summaries of the same history.
The saved experiments used fixed tree configurations and validation-fitted
probability calibration, not a search for optimal hyperparameters. Each horizon
had separate models; the old five-minute model did not learn jointly with the
shorter horizons. Five-minute endpoint forecasting and within-window upside or
adverse movement were also separate targets.

## Next work, in order

1. Inventory locally available prepared data and the old five-minute feature/label
   contract without requiring the unavailable external drive. Identify what can
   be reused and what needs reconstruction; preserve raw data and old outputs.
2. Audit feature timing, formulas, missingness, redundant summaries, and serving
   availability. Do not reduce the feature count arbitrarily or add ownership
   inputs by default. Freeze a documented input contract before fitting.
3. Specify five-minute endpoint-return buckets, eligible observations, weighting,
   and chronological train/validation/evaluation splits. Start from Alpha's agreed
   five-bucket contract unless the user changes it; do not silently inherit old
   bins. Do not silently introduce path/barrier targets.
4. Reproduce a fixed-config baseline, then run a bounded validation-only search
   over learning rate, tree count, leaves/depth, minimum leaf size, sampling, and
   regularization. Record a runtime budget before launch. Keep calibration
   separate from hyperparameter selection and evaluation.
5. Report train and validation probability loss, baseline improvement, macro-F1,
   per-bucket precision/recall, and calibration. Inspect reserved evaluation data
   only after selection; prior exposed cohorts are not a fresh final holdout.

## Curated artifact map

There are many artifacts. Use this map and the main Alpha design document for
current direction; old run statuses and historical launch instructions are not
instructions to resume jobs.

- [Current Alpha decision and GRU findings](../ALPHA_STRATEGY_DESIGN_2026-09-16.md#46-october-1-2026-gru-findings-and-decision-to-revisit-lightgbm).
- [Tiny-section memorization](gru/SECTION_OVERFIT_RESULT_2026-09-18.md) and
  [whole-coin repeated fitting](gru/REPEAT20_RESULT_2026-09-18.md).
- [Frozen training replay](../../alpha/generated/train_replay_20260930_v1/results.json).
- October 1 triage: [audit](../../alpha/generated/triage_20261001_v1/audit_status.json),
  [longer chunks](../../alpha/generated/triage_20261001_v1/memory300/result.json),
  [larger network](../../alpha/generated/triage_20261001_v1/capacity128/result.json),
  [recent features](../../alpha/generated/triage_20261001_v1/recent120/result.json), and
  [path diagnostic](../../alpha/generated/triage_20261001_v1/transaction_end_path_audit.json).
- [Historical LightGBM benchmark](../../data/ml_model/review/pre_walk_forward_v1/benchmarks/lightgbm/report.json)
  and [summary](../../data/ml_model/review/pre_walk_forward_v1/benchmarks/SUMMARY.md).
  The summary's statement that walk-forward had not started is historical.
- Completed walk-forward reports: [fold 1](../../data/ml_model/walk_forward_v1/folds/fold_01/report.json),
  [fold 2](../../data/ml_model/walk_forward_v1/folds/fold_02/report.json), and
  [fold 3](../../data/ml_model/walk_forward_v1/folds/fold_03/report.json).
- [Legacy feature/task specification](../ml_pipeline/MODEL_DEVELOPMENT.md) and
  [trainer](../../ml_pipeline/train_trajectory_lightgbm_v3.py): references for inspection,
  not authorization to restart the legacy pipeline.


## Subsequent authorized baseline: completed October 1

The user selected 11 GRU inputs plus 10 rolling features rather than the 105-feature
audit as the first fit. Same 100/50 cohort, five-minute Alpha buckets, fixed settings,
no tuning. [Results and contract](lightgbm/FIXED_RESULT_2026-10-01.md): train/validation
macro-F1 .6342/.3573, accuracy 75.47%/61.51%, active CE .6925/1.1448. Validation
probability loss beats the baseline by 15.30%, but gain recognition and the large
train/validation gap remain concerns. The next work list above is a proposal, not
an automatic training/search authorization.


## Subsequent tuning: completed October 1

[21-configuration tuning result](lightgbm/TUNING_RESULT_2026-10-01.md): validation
CE 1.11474 (2.63% better than fixed), macro-F1 .32255 (worse than fixed .35727),
moderate/large gain recall .04%/3.91% (worse). Selection used CE and reused validation;
no fresh test was scored and no model was promoted. Runtime budget ended the search.
Both models and all completed candidates are preserved; further fitting is not scheduled.


## Subsequent diagnosis: completed October 1

[Ranking, decision-rule, transfer and age audit](lightgbm/DIAGNOSIS_2026-10-01.md)
finds some upside ranking despite low argmax recall, but poor train-to-validation
transfer persists. First-five-minute gain ranking is weak. Three limited fits
(balance, feature ablation, binary diagnostic) did not solve transfer. No age
filter, new target, trading rule, or next run was adopted automatically.
