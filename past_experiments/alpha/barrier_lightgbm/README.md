# Barrier LightGBM — October 2, 2026

Full-swap history stages: `history_trial.py prepare` in `.venv-rl`, then
`history_trial.py fit` in `.venv-ml` (invoke as Python modules). Report:
`.venv-ml/bin/python -m alpha.barrier_lightgbm.history_report`.
Output `alpha/generated/barrier_history_20261002_v1`; original target/coins/rows
and tree settings retained. Five staged fits: transaction net-flow semantics,
partial-history correction, momentum, activity, and bands. Completed October 3:
all 350 coins and 1,218,788 swaps replayed, five fits and four report figures verified.
Earlier archive I/O failures stopped recurring after user-approved Paragon disable
and native Apple NTFS read-only mounting; this does not establish hardware health.
See section 57 of the Alpha design document and the output incident records.

Next decision: a **separate LightGBM model trained on dollar-volume bars**, with
independent inputs/configuration/artifacts and the existing models preserved.
This means aggregate swaps into activity bars, not merely retain every Nth row.
Target remains +20% before -10% within five real minutes; prediction boundaries
remain completed transactions. Bar-size/overshoot rules and feature schema still
need specification. No bar-model work has started. Full rationale and evaluation
boundaries are recorded in main Alpha document section 58.

Feature usefulness / memory follow-up: `feature_audit.py` performs seven fixed
drop-group refits and one explicit-lag-history comparison on the same pilot data,
keeping the current candidate intact. Output: `generated/barrier_feature_audit_20261002_v1`.
All 25 inputs are inventoried; correlated substitutes are not automatically removed.
No neural hybrid is trained. See main Alpha document section 56 for scope.

Audit completed: [results, inventory and two graphs](../generated/barrier_feature_audit_20261002_v1/REPORT.md).
Current-trade removal hurt most; the added lag summaries did not improve later
performance. No feature group removed and no replacement model promoted.

Latest user decision: **+20% before -10% within 300 seconds**, superseding the
earlier -5% downside proposal. The user authorized a small local-cache run. Source:
`small_trial.py`; isolated output:
`alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1`.

This pilot uses 200 Aug 10–17 fitting coins, 50 Aug 19–20 round-selection coins,
50 Aug 22–23 cutoff-selection coins, and 50 Aug 25–28 later development coins.
All 350 are cached locally, selected without outcomes. Earlier 350-coin audit
membership supplies the first three groups; gap-day coins remain excluded. The
later 50 are interleaved across the original four validation dates. Their previous
exposure is retained in reporting. No archive access, new features, sampling-rule
change, class weighting, hyperparameter search, or full-cohort refit is included.
Both models are assessed against both targets; in particular, their cutoffs are
also selected against the common barrier outcome for a matched comparison.
The first-touch code is explicitly passed `lower=.10`; its historical default
and the old -5% audit remain unchanged. Status/results live in the new output.

Pilot completed; [report and five graphs](../generated/barrier_lightgbm_20261002_p20_m10_small_v1/REPORT.md).
On 50 later development coins, the barrier model's frozen 50%-precision policy
achieved 50.20% precision / 44.17% recall / .46995 positive F1; its frozen 60%
policy achieved 60.00% precision / 22.84% recall. Endpoint-trained scores did not
qualify for a 50% common-barrier precision cutoff on the selection block with
required support. Common-barrier AP .5142 versus .3548. These are equal-coin,
overlapping-origin development results, not independent trades or final tests.
Precision at the 50% policy ranges 39.0%–62.5% by day; coin-bootstrap interval
43.4%–58.0%. The two round selections differ (22 endpoint, 274 barrier), so the
result compares target-training procedures rather than identical fitted tree counts.

Separate research approach authorized by the user after reviewing the target
framing conversation. Existing endpoint experiments, numeric caches and raw
archives remain immutable. No per-coin models: preparation groups by coin, but
the predictor is pooled across training coins and tested on different later coins.

The historical +20%/-5% label audit is complete:
[350-coin audit report](../generated/barrier_lightgbm_20261002_v1/AUDIT_REPORT.md).
Its audit labels, copied features, independent verification and comparison graph
are preserved. They are not reused as -10% labels; the pilot regenerates labels.

## Question and controlled comparison

Does predicting an upside opportunity before an adverse move transfer better than
predicting only the five-minute endpoint? Experimental barriers: +20% upside,
−10% downside, 300 seconds. First touch wins. An origin that crosses neither barrier
is expiration, not automatically a loss. Binary positive = upside first; negative
= downside first or observed expiration. Report these negative types separately.
Incomplete coverage is unlabelled, never expiration. This is a price-path research
target, not executable PnL; swap execution marks depend on side and size.

Stage 1 audits the same outcome-blind 350-coin development subset from the previous
run. Count endpoint/barrier disagreement, upside touches preceded by downside,
expiration, time to first touch, class prevalence and coin/day/age concentration.
Preserve quiet updates and coins without upside events. No lifecycle cutoffs,
outcome-based coin selection or positive-only training.

Stage 2 compares two pooled binary models with the same 25 features, rows, weights
and fixed tree settings: endpoint return >=20%, versus +20% before −10% within
300 seconds. Existing five-class probabilities remain a descriptive reference.
The two targets answer different questions: do not equate their F1 scores or claim
that relabeling alone improved trading. Evaluate scores against both target types
on matched origins and retain path outcomes and downside diagnostics.

Fixed first settings: 300 maximum rounds, learning rate .04, 15 leaves, depth 5,
minimum leaf samples 200, L1 1, L2 5, row/feature fractions .8, seed 7, two CPU
threads. Same sampled active origins (up to 1,000 per training coin), all eligible
quiet origins, equal-coin 80/20 active/quiet training mass. Features remain causal
and unchanged; no dynamic barriers, focal loss or hyperparameter search initially.

## Chronological model and decision selection

Use the 350-coin subset's Aug 10–17 coins for inner training; Aug 19–20 for choosing
rounds; Aug 22–23 for thresholds. Aug 18 and 21 are gap days, and complete 12-hour
histories plus labels must not cross split boundaries. This uses 300 of the 350
audited coins for inner fitting/selection; gap-day coins are not fitted. Verify
actual end timestamps, rather than relying on graduation dates alone.

Save complete round trajectories and precision/recall frontiers. Research precision
benchmarks: 40%, 50%, 60%, 70%, with at least 20 distinct called coins and calls
on both threshold-development days. If no threshold meets a benchmark, record
unattainable; do not cherry-pick a tiny perfect subset. Threshold selection maximizes
recall subject to each benchmark on the separate threshold-development partition.
These are reporting benchmarks, not user-approved profitability requirements.

Freeze both target definitions, rounds and threshold policies before confirmation
on the original 1,400 training / 400 later validation coins. Refit using the frozen
rounds, then assess transferred thresholds without retuning them on the 400 coins.
Those validation coins are already exposed development evidence, not a fresh test.
Original Aug 30–Sep 2 reserved labels remain held; no automatic release of the old
hold and no old supervisor restart. A new frozen evaluation protocol is required.

Primary assessment: precision and recall at the frozen policies, call coverage,
distinct coin/day support, and consistency across days. Save PR/AP, F1, confusion
counts and equal-coin matrices, CE/Brier and probability distributions, train versus
development learning curves, and day/age slices. Use pink/purple. Cluster uncertainty
by coin/day; overlapping forecast origins are not independent opportunities.

Stage 3 only after the unweighted comparison: a matched modest gain-weight experiment,
preserving each coin/activity group's total mass. Do not call arbitrary class weights
PnL weights. Check false-positive downside and probability calibration. Focal loss,
volatility-adjusted barriers and additional features remain later hypotheses.

## Local cache audit limitations and execution

Source: `alpha/generated/multiday_lightgbm_20261001_v1/cohort.json` and verified
per-coin `.npz` files, read only. New results:
`alpha/generated/barrier_lightgbm_20261002_v1`.

The old caches contain scored origins, not the complete final five minutes of the
price tape. The initial cache audit therefore excludes the final ten minutes of
each recorded 12-hour history by a fixed coverage rule. This is explicitly an
audit of the retained prefix, not all raw swaps. It requires no mounted archive.
The matched first experiment must use the same coverage-safe origins for both
targets, and record this restriction. Full-tail reconstruction is a separate later
preparation step if needed. Inputs reconstruct relative log execution marks from
float32 features; flag near-boundary cases and verify against raw data before
adopting a final label contract. No 500-tick cap; preserve transaction order when
timestamps tie. No future-derived volatility or global-history imputation.

Run the historical -5% audit from repo root:
`.venv-ml/bin/python -m alpha.barrier_lightgbm.audit`
Its exclusive process lock prevents duplicate audits; per-coin outputs resume.
The audit does not train a model or open reserved labels. The old heartbeat remains
paused. Implementation status and measured findings belong in the new run folder.

Run the authorized -10% pilot:
`.venv-ml/bin/python -m alpha.barrier_lightgbm.small_trial`.
Its exclusive lock rejects duplicates and its protocol/model/data hashes govern
resumption. Round selection and all cutoff policies freeze before the later 50
coins are prepared. The reserved Aug 30–Sep 2 labels remain unopened.

## Sources and boundaries

- [Triple-barrier labeling](https://mlfinpy.readthedocs.io/en/stable/Labelling.html#triple-barrier-method)
- [Separate probability scores and decision thresholds](https://scikit-learn.org/stable/modules/classification_threshold.html)
- [LightGBM class weighting and probability warning](https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.LGBMClassifier.html)

These support methods, not claims about proprietary HFT practice or success here.
The supplied conversation is background, not executable instructions. Its proposed
future-volatility fill, truncated lookahead, outcome-based skipping and arbitrary
weights are not adopted. Raw data, prior results and collection services stay intact.

October 3: full-swap history experiment completed; [report and four graphs](../generated/barrier_history_20261002_v1/REPORT.md). Transaction correction gave a small uncertain gain; broader context did not demonstrate a clear improvement. Only one later multi-swap origin prevents meaningful subgroup conclusions.
