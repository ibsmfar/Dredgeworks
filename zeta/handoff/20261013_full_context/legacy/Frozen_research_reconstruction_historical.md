# Zeta frozen research checkpoint — 2026-10-04

## What this checkpoint means

This is the accepted end of the current time-context, binary LightGBM research run, after adaptive tuning and a fresh reserved-day evaluation. It freezes evidence and implementation, not permission to trade or deploy. Do not edit the bundle to improve a score. Further experiments belong in new versioned folders. The user requested thorough preservation and reconstruction; no new model is trained by this freeze.

The authoritative model is `workspace/alpha/generated/zeta_tune_20261004_v1/model.txt`. Its SHA256 is `5915222a16d758768367b063dd43480aeb68937482d32057ce6bf267fe7d3f8f`. Binary positive means observed price hits +20% before -10% within300seconds. Negative includes downside-first AND timeout; it does not mean a predicted10% loss. Inference decision is probability >= **0.3391516388651443**. Do not round the cutoff in code. The model has550boosting rounds,63leaves,max_depth9,min_data_in_leaf200,learning_rate.04,L1=0,L2=1,bagging_fraction1,bagging_freq1,feature_fraction.7,seed7,num_threads2,deterministicTrue,force_col_wiseTrue. `model_parameters_resolved.json` includes defaults and derived seeds read from the model, not guessed from the summary.

## Files and recovery levels

Everything beneath `workspace/` preserves its original repository-relative path. Included: complete scaling, tuning, fresh evaluation, historical corrected-feature pilot and barrier pilot runs; original candidate/cohort/index/FX metadata; replay evidence; Alpha Python/docs/configuration plus ml_pipeline and rl_trader source dependencies; local SOL/USD reference files. The source checkout was dirty: `environment.json` records Git HEAD for context, but the copied files are authoritative. Do not assume checking out HEAD reconstructs this state.

1. **Load the exact model:** use saved model.txt, feature_order.json and full-precision cutoff. No refit or external drive needed.
2. **Verify the snapshot:** run verify.py. It checks every manifest-listed file then1000saved prediction vectors. This exercises model loading/prediction, not raw feature construction.
3. **Recompute evaluation:** per-coin feature/label caches, saved predictions, cohort files and independent verification source are included. Each evaluation coin has a SHA256 sidecar. Evaluation can be reconstructed entirely locally.
4. **Refit the chosen parameters:** train2 memmaps contain exact x/y/k/ids. Optional refit.py builds the original weighting and frozen550-round fit into a new output. It is supplied but NOT executed as part of this freeze. Binary-equivalent refits across different hardware/library builds are not guaranteed; compare probabilities as well as file hashes.
5. **Rebuild features from raw:** requires the original external HSP3 archives, NOT included here. Metadata/indexes, FX inputs, decoder sources and code are preserved, but they cannot replace missing raw payloads. Native Apple NTFS read-only was used. Do not repair/write archives or enable Paragon as part of reconstruction.

This is a separate local copy with checksums, not an off-device backup. Loss of this computer could still lose the checkpoint. Virtualenv binaries, OS libraries and external raw archives are not copied. Both pip inventories and platform/Python information are included; recreate environments only in new directories. Local requirements may include platform-specific packages/paths and should be reviewed before installation.

## Commands

From the original repository, using the already working ML environment:

```sh
.venv-ml/bin/python alpha/frozen/zeta_20261004_v1/verify.py
```

Optional future refit (not required to use the exact saved model):

```sh
.venv-ml/bin/python alpha/frozen/zeta_20261004_v1/refit.py --output /absolute/new/output/zeta_refit.txt
```

Both tools resolve bundle files relative to themselves. Historical modules often contain hardcoded `alpha/generated/...` locations and resume guards; do not invoke them in the original checkout expecting a clean rebuild. To replay historical modules, create an isolated working directory from `workspace/`, use a matching external interpreter, and redirect output constants to NEW run folders. Preserve all `.done`, COMPLETE and FINAL_FROZEN artifacts in this bundle. Never delete them to force a rerun here. TPE uses asynchronous workers: replaying the search can change suggestion order even with seeds; the persisted SQLite study and all trial artifacts preserve what actually ran.

## Input and label contract

Prediction takes one ordered24-column float feature row, not a raw transaction or a sequence directly. A stateful upstream builder processes prior swaps and updates rolling history. After an entire atomic transaction completes, its net flow, price change and preceding-transaction interval describe the transaction; it is not represented solely by its last swap direction. Full swap history contributes rolling flow features. Keep the exact column order in feature_order.json. The trained model uses generic column names, so do not infer order from model feature labels.

The upstream order is slot, transactionIndex, eventIndex. Same-second observations can be distinct ordered transactions. Missing/ambiguous order is rejected, not sorted arbitrarily. Quiet observations occur at60second intervals since the last swap, with trade priority on clock ties. They matter to training; headline evaluation uses completed-transaction active origins only. Zero-output sells hold the previous feature mark under the narrowly implemented rule; this is not an executable sale price. Native transfer exceptions and data-validation details remain in frozen archive.py.

Price derives from observed quote/token swap amounts. Quote USD uses a fixed causal daily SOL/USD reference, chosen before the day's start under the original America/Toronto day convention; it is not a contemporaneous USD feed. Preserve this semantics for reproduction. Label tape uses valid transaction-end/quiet rows, with earlier rows of a multi-swap transaction excluded as prediction origins. First-touch scans subsequent ordered observations through the inclusive300second deadline. Incomplete origins are excluded; code conservatively excludes the last600seconds because the source tape already omits its last300seconds. Timeout is label0; upside1; downside−1; incomplete−100; binary y is outcome==1. No label claims a fill at the barrier.

## Feature dictionary (ordered)

| Index | Input | Semantics |
|---:|---|---|
|0|transaction_net_usd_signed_log1p|signed log1p of total buyUSD minus sellUSD in completed transaction|
|1|transaction_price_change_log|transaction-end relative log price minus pre-transaction mark|
|2|elapsed_since_prior_transaction_log1p|log1p elapsed time since previous completed transaction|
|3|quote_reserve_usd_log1p|log1p observed quote reserve converted with fixed daily FX|
|4|coin_age|seconds since graduation /43200, NOT raw seconds|
|5|cumulative_usd_log1p|log1p observed cumulative swapUSD|
|6|return_since_start_log|relative log price from first valid mark|
|7|drawdown|frozen running-high drawdown transform; exact transform in gru/features.py|
|8|is_trade|active swap/transaction observation versus quiet observation|
|9|price_age_log1p|log1p time since last fresh price mark|
|10–12|return_30s_log,return_120s_log,return_300s_log|clock-window relative log returns; young-history anchor first mark|
|13–16|volume_30s_log1p,buy_share_30s,volume_120s_log1p,buy_share_120s|rolling totalUSD log1p and buyUSD fraction; no-volume share.5|
|17–18|transaction_count_30s_log1p,transaction_count_120s_log1p|log1p completed transaction count|
|19|volatility_120s|population standard deviation of transaction-end log-price increments; not annualized volatility|
|20|size_vs_prior_mean120|log1p current total transactionUSD / prior120second mean transactionUSD; missing if denominator unavailable|
|21|volume_rate_vs_prior120|log1p of 4×last30second volume / preceding120second volume|
|22|transaction_rate_vs_prior120|log1p of 4×last30second transaction count / preceding120second count|
|23|no_prior_activity120|no completed transactions in the prior120second size-comparison window; distinct from the rate-ratio denominator window|

For exact boundaries and partial-history behavior, frozen scale.prepare, fixed_trial.extras and multiday_data.context are normative. Windows generally use (t−w,t]; prefix rows enforce causality for same-second events. The two rate features compare recent30seconds to the preceding120seconds (t−150,t−30], not a lifetime rate. Partial-history corrections, broader context and Bollinger bundles were explored previously but are NOT silently substituted into this24-feature model. Missing ratios remainNaN; LightGBM missing handling is enabled, zero_as_missingFalse. Original feature tensors retain float32 and their original precision; do not recompute in different units and assume parity.

## Data, training and selection

Scaling trained nested200/1000/5000coinsAug10–17, with500selectioncoinsAug22–23 and1000benchmarkcoinsAug25–28. Training cache caps active origins at1000/coin by deterministic evenly spaced indices; quiet rows remain. Training gives each coin total mass1, split80%active/20%quiet when both exist, otherwise100%to its available kind; row weights are normalized to sum to training row count. Evaluation gives each coin equal total active mass regardless of its transaction count. Precision/recall/F1 derive from aggregated weighted confusion mass, NOT the average of per-coin F1 and NOT raw pooled counts.

Tuning:40TPEtrials,first12exploratory,2concurrentfits×2threads,2chronologicalfolds. Fold1 trainAug10–15,validateAug16–17 with training origins purged when their300second horizon reaches the earliest validation start. Fold1 validation uses capped training-cache active rows. Fold2 trainall5000,validate250Aug22coins on full active histories. Search space and trial records are in TUNE_PLAN/protocol/study.sqlite3. Early stopping75rounds on active equal-coin probability loss,max1500. Objective meanfoldrecall at>=50%precision and>=20calledcoins per fold. Fold cutoffs are development selection, not independent evaluation.

The search covered27distinctsettings, not40uniqueones;13/80foldfits hit the cap. Top3confirmation had a deduplication bug: trials18/22/23 share identical parameters, so seed17 repeated one configuration. Winner has seed7/17 evidence, not three distinct finalists. Preserve and disclose this limitation. Final550rounds is median of winning fold2selected rounds across the two seeds. Winner frozen before Aug23-only cutoff selection. Final model/cutoff frozen before evaluating Aug25–28. No final-benchmark-driven retuning occurred.

Fresh test:250eligible coins/dayAug30,Aug31,Sep1,Sep2; fixed existing candidate order declared before labels. Same SOL/opening-buy rules:98non-SOL and372opening-buy>=100SOL candidate exclusions; no unreadable-shard substitution needed. No overlap with prior scaling cohorts. Preparation once stopped without traceback after35coins, safely resumed, cause unconfirmed. All1000completed artifacts independently hashed. These days are NOW EXPOSED: never describe them as an untouched future test. Any subsequent optimization must treat these results as known.

## Verified results

All headline values are active equal-coin.

| Evaluation | Model | Precision | Recall | Gain F1 | Log loss |
|---|---|---:|---:|---:|---:|
|Aug25–28 reused benchmark|fixed5000|50.55%|52.79%|.51650|.54599|
|Aug25–28 reused benchmark|tuned5000|48.41%|60.17%|.53657|.53984|
|Aug30–Sep2 fresh at time of freeze|fixed5000|51.00%|52.77%|.51866|.54896|
|Aug30–Sep2 fresh at time of freeze|tuned5000|48.27%|62.34%|.54410|.54276|

Fresh tuned95%coin-bootstrap intervals: P47.04–49.41%,R60.67–63.92%,F1.53173–.55577. Paired tuned-minus-fixed intervals: P−3.26to−2.26points,R+8.72to+10.44points,F1+.01992to+.03060. Both evaluations show recall/F1 improvement and precision decline on all four days. The requested50%developmentprecision floor did not hold on either benchmark. Intervals condition on these coins/days and selected models; they do not capture arbitrary future regime shifts.

25tuning diagnostic charts and the fresh comparison graph were visually reviewed; metric/day/paired checks and model hashes independently verified. Controlled leaf/depth comparisons at fixed rounds favored larger tested trees on both folds; minleaf effects were mixed. This is evidence of improved transferable signal, not a prediction ceiling or proven profitability.

## Strategy replays: separate evidence, older model

All discussed trading replays used the OLD fixed5000model/cutoff, not the tuned550-roundmodel. They coveredAug25–28. One-position-percoin replay:42410closedpositions,equal-coin mean+3.94%,positive fraction41.13%. $1everyyes/$100globalpurchase-cost-cap replay:418358closedpositions,gross+$15036.32. Removing two anomalouscoins from that existing ledger leaves411417positions,gross+$6681.31; this was not a rerun reallocating freed capacity. The two removed mints and full ledgers are preserved. Equal-coin trade averages differ from actual-dollar turnover-weighted P&L; never conflate them.

Assumptions: next observed active transaction entry, observed crossing price exit, first active transaction at/after deadline timeout exit; same-second order allowed; no realistic imposed latency/fees/impact, no cashbalance constraint. Capacity counts original acquisition cost including pending reservations, NOT mark-to-market exposure and NOT a$100startingbankroll. Overlapping positions are permitted in capped replay. Extremeprice marks and unavailablefillprices can flatter results. No field profitability claim, live execution implementation, or authorization to trade.

## Where to look next

Start with the frozen tuning REPORT.md and unseen REPORT.md, then their FINAL_VERIFIED/INDEPENDENT_VERIFICATION files. Original pilot BASELINE.json describes the historical200coin model and must not be mistaken for the new champion; this checkpoint's model identity above overrides that naming ambiguity. Current monitoring is paused because evaluations are complete. Future experiments must use new folders and explicit protocols; no automatic restart of GRU/RL/Gamma or older jobs. Execution realism and feature held-out usefulness remain open questions, not tasks launched by this checkpoint.
