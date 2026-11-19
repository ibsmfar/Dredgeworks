# Alpha

**Zeta now lives in [../zeta/](../../zeta/README.md).** Its research, generated results and frozen checkpoint were moved there with compatibility links at the old paths. New Zeta execution work belongs in `zeta/execution/`. Historical Alpha notes below are retained.

Current direction: **[Zeta](zeta/README.md)**, the frozen transaction-corrected
time-context model (active equal-coin P50.24/R45.43/F1 .4771).
[Scaling experiment](generated/zeta_scale_20261003_v1/REPORT.md) completed October 4;
200/1000/5000 nested coins, fixed features/settings, equal-coin evaluation.
Gamma results below are historical diagnostics.

Latest: [Gamma early-stopping check](generated/gamma_1k20_earlystop_20261003_v1/REPORT.md) complete.
Earlier validation chose64 rounds; small probability-loss improvement, gain detection
remains weak. No broader-context features added in this isolated check.

Latest: [$1,000 / 20-bar Gamma pilot](gamma_1k20/README.md) completed.
Same original $1,000 rows, median20-bar span36 seconds; fixed-settings results
did not improve. No tree tuning performed.

Latest: [$10,000 / three-bar Gamma pilot](gamma_10k/README.md) completed.
2,932 training rows; median full three-bar context 48 seconds on later rows.
Fixed model, no tuning; results remain weak.

October 3: [Gamma dollar-bar pilot](gamma/README.md) completed and verified.
See its [report and figures](generated/gamma_20261003_v1/REPORT.md): weak gain
classification, reduced coin coverage, short actual 10-bar context, and an
overfitting signal. No automatic tuning or promotion.

October 2: authorized separate [barrier LightGBM approach](barrier_lightgbm/README.md).
Latest target is **+20% before -10% within five minutes**. A small, fixed-parameter
comparison is authorized using local caches: 200 fitting / 50 round selection /
50 cutoff selection / 50 later development coins. Earlier -5% audit outputs remain
historical. New run: `generated/barrier_lightgbm_20261002_p20_m10_small_v1`.
Pilot complete: [report and graphs](generated/barrier_lightgbm_20261002_p20_m10_small_v1/REPORT.md).
Barrier model's frozen 50% policy: later development precision 50.2%, recall 44.2%,
positive F1 .470. This remains a small, exposed-development result with overlapping
origins and unverified executable prices; reserved labels stay held.
First audit endpoint-versus-path labels, then compare matched endpoint and
upside-first binary predictors, with precision-first chronological threshold
selection. Existing features/settings stay fixed initially; weights come later.
Old outputs remain intact and reserved evaluation remains held.

Current direction, October 1: set aside further GRU experimentation and
[revisit LightGBM](../../docs/alpha/REVISITING_LIGHTGBM_2026-10-01.md), focusing on causal feature
cleanup, five-minute return-bucket probabilities, and bounded hyperparameter tuning.
A [fixed LightGBM baseline](../../docs/alpha/lightgbm/FIXED_RESULT_2026-10-01.md) is now complete:
21 inputs, same 100/50 cohort, no tuning. Train/validation macro-F1 .6342/.3573;
validation probability loss beats baseline by 15.30%, with weak gain recall.
[Bounded tuning](../../docs/alpha/lightgbm/TUNING_RESULT_2026-10-01.md) also completed: 21 configurations,
2.63% lower validation CE than fixed, but lower macro-F1 (.3225) and worse gain
recall. Selected validation scores are not fresh test results.
[Follow-up diagnosis](../../docs/alpha/lightgbm/DIAGNOSIS_2026-10-01.md) finds modest upside ranking
hidden by argmax, a remaining transfer gap, and weak first-five-minute upside
ranking. Limited balancing/ablation/binary fits completed.

The user mounted Emerald and authorized the [multi-day experiment](../../docs/alpha/lightgbm/MULTIDAY_PLAN_2026-10-01.md):
1,400 train / 400 validation / 400 reserved evaluation coins, chronological day gaps,
controlled context/feature experiments, learning and complexity curves, bounded tuning,
and full per-class/probability reporting. All 30 bounded control fits are complete in
`generated/multiday_lightgbm_20261001_v1`; see the
[validation report and graphs](generated/multiday_lightgbm_20261001_v1/VALIDATION_REPORT.md).
Best control CE 1.0005, macro-F1 .3400; moderate/large gain F1 .0362/.1706 remains weak.
Reserved labels remain unopened under the user-directed gain-precision review hold.
The completed control run does not establish a gain policy. Older GRU/RL jobs remain stopped.

Latest findings and decision: [main Alpha context, October 1 update](../../docs/ALPHA_STRATEGY_DESIGN_2026-09-16.md#46-october-1-2026-gru-findings-and-decision-to-revisit-lightgbm).
The GRU cause remains unresolved. October 1 triage treatment fits completed and
saved their results; work stopped at the user's request because it took too long.
Additional practice/update frequency was excluded. The earlier search remains
stopped and its health-check automation paused; no automatic resumption is authorized.

Frozen sample reference: [five-minute class distribution by split](generated/cohort_class_profile_20260930/PROFILE.md),
with raw counts, equal-coin proportions, and separate active/quiet profiles for future comparisons.

Earlier experiment: [training-only standardization comparison](../../docs/alpha/gru/SCALING_RESULT_2026-09-30.md).
It produced modest, mixed changes, not a fix for upside recognition. Original weights remain unchanged.

Previous experiment: [moderate class-weighting comparison](../../docs/alpha/gru/CLASS_WEIGHT_RESULT_2026-09-30.md).
It did not improve the saved ordinary-loss GRU overall; original weights are unchanged.

Previous experiment: [quiet-aware GRU and nonrecurrent baseline](../../docs/alpha/gru/QUIET_RESULT_2026-09-29.md).
This separate eleven-input experiment adds quiet-update identity and price age,
carried-forward targets and 80/20 within-coin loss weighting. Older nine-input
scaffolding and experiment results below remain historical and unchanged.

This folder is the workspace for Alpha. New Alpha code, analysis, tests, and documentation belong here. The rest of the repository remains in place; creating this workspace does not restart or clean up earlier strategies.

## Start here

Read [AGENTS.md](AGENTS.md), then the [Alpha design document](../../docs/ALPHA_STRATEGY_DESIGN_2026-09-16.md). The existing design document remains the single design reference; it has not been copied or moved. Later explicit user decisions supersede it.

Alpha is a research design, not an implemented or validated trading strategy. It explores post-graduation transaction sequences with tracked context and a candidate recurrent forecasting model. The proposed output is probabilities over non-overlapping five-minute return buckets, with a separate holdings-aware decision layer still to be designed. Spot only: no shorting, leverage, or RL. Results must not depend on rare runners rescuing repeated losses.

## Data and infrastructure

Emerald stays in its existing location. Its local acquisition controls and documentation are in [continuous_first12h](../../acquisition_sprint_20260907/continuous_first12h/README.md). Reference existing raw data rather than copying it into this folder. Check current paths, coverage, and availability before use.

Existing collection and decoding infrastructure is shared with older strategies. Inspect dependencies before reusing it; do not delete, relocate, restart, or reconfigure it as part of Alpha setup. Legacy names do not make raw data or shared utilities disposable.

## Organization

Keep the initial workspace small. Add implementation, tests, research reports, and generated-output directories here only as work requires them. Generated datasets and checkpoints must be explicitly excluded from Git before they are produced. Do not commit credentials or raw transaction archives.

## GRU infrastructure

The [GRU scaffold](gru/README.md) provides nine prepared features (no ownership
inputs or missingness channels), a small recurrent forecast model, per-coin inference sessions, and synthetic
tests. One authorized single-coin trial has now completed; see
[the trial result](../../docs/alpha/gru/ONE_COIN_RESULT_2026-09-18.md). No trading deployment has been run. Its documented current
contract incorporates later decisions (USD amounts and the opening-buy gate) that
supersede the original design document where they differ.
