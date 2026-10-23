# Zeta research and model history

## Strategy and original motivation

The system predicts opportunities in graduated Solana PumpSwap coins from recent causal swap activity. The original Zeta 1.0 binary task asks whether observed price reaches +20% before −10% within 300 seconds. Upper first is positive. Lower first and timeout are negative. Unknown/incomplete coverage is not an invented failure. Quiet and active decision rows have prescribed weights; multiple decisions in one coin are correlated examples, not independent assets.

Zeta 1.0 seemed promising in classifier evaluations and some early runs, but lower-first outcomes often lost much more than 10%. The −10% threshold meant −10% or worse. The label discarded how bad that loss became. This made simplistic EV using +20% winners and −10% losers wrong. The eventual executed sale can also fall short after an upper trigger. The model chooses opportunities; admission, inventory, fills, fees, retries, and actual exit management remain execution responsibilities.

The user believes prior folds and hyperparameter tuning were competently performed. That was a reason to prioritize target and feature construction over random retuning. Do not claim the model has already been optimized for corrected labels; those labels did not exist in the old fits.

## Ideas considered before Zeta 3

The user initially proposed keeping +20% first as success and also accepting a −10% stop-first event if it stayed roughly above −10%, or above a tolerance such as −12%, for 30 seconds. A later fall from second 31 onward could be acceptable because enough time to exit had existed. Window length and tolerated deterioration were two knobs; 10 seconds was also discussed.

The problem with calling manageable losing trades positive was recognized: a classifier could earn high success precision by consistently selecting safe −10% losses. A manageable loss is a risk outcome, not a winning trade. Four mutually exclusive first-touch outcomes were discussed: upper first, manageable stop first, severe stop first, and timeout. Predicting separate upside and downside risk with two models was discussed as an established decomposition, but was not the chosen Zeta 3 experiment. A proposed binary risk filter would have screened existing upside signals; it would have been a new supervised target, not a magic execution switch.

Return regression was also discussed because loss magnitudes matter to EV. A regression tree output is an estimated average conditional return, not a lower-bound guarantee; a small leaf with roughly ten examples can still estimate +4% while a future example loses −20%. Support, uncertainty, tails, calibration, and fresh evaluation matter. No special model scheme can enforce a loss cap in a discontinuous market. The conversation asked why high-frequency firms can manage these issues; no proprietary practice was verified for Zeta.

Triple barriers connect labels to a timed trade policy rather than arbitrary fixed-time future returns. They preserve event order and distinguish upper/lower/timeout. They do not make the stop an exact fill, retain payoff magnitudes in a binary label, guarantee execution, or cure an unavailable entry reference. The book was discussed conceptually; do not fabricate a book quote or page reference absent the pasted source.

## Zeta 1 identity and historical evaluation

Model: `/Users/ibrahim/anon_code/kill_trenches/zeta/generated/zeta_tune_20261004_v1/model.txt`.

SHA256: `5915222a16d758768367b063dd43480aeb68937482d32057ce6bf267fe7d3f8f`.

Frozen cutoff: `0.3391516388651443`; 550 boosting rounds. The authoritative frozen metadata reports earlier fresh equal-coin precision 48.2665%, recall 62.3443%, and F1 54.4095%. The user remembered roughly 50.5% and 48%; do not silently convert remembered precision into accuracy. A later 55.80% baseline precision belongs to a different reduced evaluation/policy. It is not the baseline's universal precision or trading win rate.

Nested original scale cohorts included 200, 1,000, and 5,000 training coins, 500 selection, and 1,000 evaluation. Earlier shard exclusions/substitutions were outcome-blind and documented. Genesis later used 250 coins on each of August 30, August 31, September 1, and September 2. It was initially reserved evaluation but is now repeatedly examined and exposed.

The full original 24 feature order, tuning reconstruction, and earlier fold details remain in the copied frozen reconstruction and October 10 historical report. Do not reorder or silently add features during comparison. Average execution price can remain an informative feature; the target price basis is the diagnosed defect.

## Zeta 2 execution-aware branch

Zeta 2.1 used +20%/−10%, Zeta 2.2 +20%/−5%, both 300 seconds starting at a modeled delayed buy fill. Labels were conditional on $1 ticket size, pool quotes, fees, 1% buy minimum-output constraint, and latency assumptions. These were not just the old labels shifted by a fraction of a second.

Both binary barrier classifiers and fixed L2 executed-net-return regressions were fitted with reused tree settings and 550 rounds. Regression included known failed-buy fee losses; unknown/nonfillable/unresolved sells had no fabricated target. Four fits completed October 7. These are experimental branches; the final target remained open and none was designated live policy. Independent overlapping candidate return sums are not a shared-bankroll portfolio result.

The shared Genesis replay for the two barrier models was negative in both existing-account and standard ATA scenarios. It used the earlier overlay engine subsequently found to generate incompatible reserve states, so it is historical context, not a clean final benchmark. Exact saved books are in `genesis_zeta_2_barrier_20261007_v1/replay`. Its decoded local tapes remain valuable and were reused by later audits.

A null-creator fee repair was verified: null identity means creator fee effectively zero even if the nominal event rate says otherwise. Old bad coin output was retained under `zeta_v2_setup/superseded/20261006T223203Z`. Do not add buyback or holder-reward allocations as separate fees.

## Zeta 3 chosen change

The user chose to preserve Zeta 1 binary labels/features/settings and punish severe stop-first negatives more heavily. Training samples retain labels 0 or 1; no multiclass or regression substitution occurred. A severe negative's predicted positive probability creates more weighted binary loss, gradient, and fitting pressure than a mild negative's error.

For each stop-first origin, include the first stop-crossing mark and all later ordered observations through crossing +4 seconds, inclusive. Earlier events in the same recorded second are excluded if they precede the crossing. Let L be the magnitude of the worst loss in that interval; x=max(1,L/0.10). Multiplier is `1+x*ln(x)`. At losses of 10/12/15/20/25/50/100%, multipliers are approximately 1/1.2188/1.6082/2.3863/3.2907/9.0472/24.0259.

Four seconds was explicitly chosen by the user as a deterioration window. It is neither measured execution latency nor an assumption we sell at the worst mark. Too-short windows miss deterioration; too-long windows can reject too many opportunities. Positive and timeout examples keep multiplier 1; larger winners are not rewarded more in this experiment. With a fixed +20% exit, maximum later upside is not automatically realizable reward. Sample severity weights are training costs, not economic returns.

`equal_coin`: multiply original weights by severity, restore original mass per coin and active/quiet group, then globally scale to row count. This emphasizes severe examples inside a coin without automatically allowing crash-heavy coins to dominate total learning mass.

`unnormalized`: multiply original weights and only globally scale, allowing severity to change each coin's total influence. It does NOT mean every trade has equal weight. Both preserve original weighting before severity. Weighted classifier scores are not calibrated probabilities; a shifted score distribution can require a different cutoff. Downside weighting may reject more opportunities, but its intended benefit is reject severe losers while retaining winners, not mechanically improve every accuracy/precision/recall/F1 metric.

Settings: binary objective; learning rate 0.04; 63 leaves; depth 9; minimum leaf data 200; feature fraction 0.7; L2 1; L1 0; bagging fraction 1; seed 7; deterministic column-wise fitting; two CPU threads; 550 rounds. No new folds, broad tuning, early stopping, extra models, or live deployment.

## Preparation and retained scope

Original scope 5,000 train / 500 selection / 1,000 evaluation. Storage errors prevented 77 original coins from preparation. The user explicitly excluded those 77 in a separate local-only reduced run, preserving the incomplete full protocol and all completed checkpoints.

| Split | Original | Excluded | Retained | Retained rows |
|---|---:|---:|---:|---:|
| Training | 5,000 | 8 | 4,992 | 6,211,653 |
| Selection | 500 | 32 | 468 | 2,128,479 |
| Evaluation | 1,000 | 37 | 963 | 5,179,719 |
| Total | 6,500 | 77 | 6,423 | 13,519,851 |

Forty-nine early deferral checkpoint metadata ordinals shifted by one. The reduced runner reconciled those against the original cohort and verified exact retained training-row feature/label parity, rather than editing the old checkpoints. Full original matrix parity is correctly false because eight training coins were removed. All retained checkpoint/model digests were checked.

Model hashes: equal_coin `9b95b5ae0fad6f68cfbcbb439202d88b35e30aaed346631449107bf9a98ae0f4`; unnormalized `96f189439eff8516b111de654a071b2e947d5ec3d4ef80749c2721eaa2d6609b`.

The equal-coin fit took roughly 163 seconds; most elapsed time was raw archive reading/decoding, reconstruction, integrity checks, and storage stalls. Completion was 2026-10-10 11:46:02 UTC. Original baseline training still used its original 5,000 coins, while Zeta 3 trained on 4,992. The evaluation comparison uses the same retained 963 coins. Missingness may be nonrandom, but the user does not regard 77 exclusions alone as invalidating all findings; quantify it instead of dismissing the work.

## Initial economic proxy and cutoff changes

First before/after evaluation used original decision-price entry and the observed held mark at barrier crossing +1 second, or timeout +1 second; illustrative independent $1 tickets and a fixed 20,000-lamport pair cost. It did not include AMM impact/setup/failure/shared cash/capacity. Matched-count candidate sums are not executable portfolio PnL. At 858,722 called active rows per model, both variants reduced severe loss tails; equal_coin did not improve mean proxy return, unnormalized modestly did. See copied full `VALIDATION_REPORT.json` for exact values.

Saved proxy-development cutoffs were equal_coin 0.17331503299940124, unnormalized 0.15506738227455963, baseline using the same proxy objective 0.40892398046055134. Baseline frozen 0.3391516388651443 remained preserved. The objective was maximum equal-coin proxy contribution with at least 20 called coins, Aug 23 only; Aug 22 retained selection coins were not used for this cutoff objective.

Development score bands 20/10/5/2%, then 5/1/0.5/0.1% were explored. Later fair comparisons use equal signal rates on the same 240 retained Aug 23 coins and 958,087 active rows, rather than different model-specific activity fractions. At 0.5%: Zeta 1 cutoff 0.6521427159944071; equal_coin 0.43642426752730523; unnormalized 0.4137037844122893. Ties mean 4,793 calls for equal_coin versus 4,791 for the others. Cutoff values are not directly comparable probabilities across models.

## Most recent classification metrics under the old labels

Same 963 previously reused out-of-training evaluation coins, active rows, each coin equal total weight; fixed 0.5% development cutoffs:

| Model | Precision | Recall | F1 | Accuracy | AUC |
|---|---:|---:|---:|---:|---:|
| Zeta 1 | 73.90% | 15.94% | 26.23% | 71.47% | 0.7313 |
| Zeta 3 equal_coin | 81.22% | 5.82% | 10.86% | 69.61% | 0.6749 |
| Zeta 3 unnormalized | 78.71% | 7.11% | 13.03% | 69.84% | 0.6720 |

These metrics use the original swap-average target now shown to disagree with purchase-time prices. They are neither live success probabilities nor metrics for a newly retrained corrected target. High precision can coexist with low recall, and class prevalence makes accuracy a weak sole objective. The recent audit fixes the measurement problem; feature selection and tuning remain future decisions, not established remedies.

## Exact original feature order

These are the frozen 24 channels. Quiet versus active weighting and causal origin alignment matter; the labels should not be rebuilt from these compressed channels alone.

1. `transaction_net_usd_signed_log1p`
2. `transaction_price_change_log`
3. `elapsed_since_prior_transaction_log1p`
4. `quote_reserve_usd_log1p`
5. `coin_age`
6. `cumulative_usd_log1p`
7. `return_since_start_log`
8. `drawdown`
9. `is_trade`
10. `price_age_log1p`
11. `return_30s_log`
12. `return_120s_log`
13. `return_300s_log`
14. `volume_30s_log1p`
15. `buy_share_30s`
16. `volume_120s_log1p`
17. `buy_share_120s`
18. `transaction_count_30s_log1p`
19. `transaction_count_120s_log1p`
20. `volatility_120s`
21. `size_vs_prior_mean120`
22. `volume_rate_vs_prior120`
23. `transaction_rate_vs_prior120`
24. `no_prior_activity120`
