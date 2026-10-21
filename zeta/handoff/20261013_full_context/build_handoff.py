from pathlib import Path
import json, hashlib, shutil, datetime, subprocess, re
R=Path('/Users/ibrahim/anon_code/kill_trenches');G=R/'zeta/generated';O=Path(__file__).parent
stamp=datetime.datetime.now(datetime.timezone.utc).isoformat()
read=lambda p:json.loads(p.read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
sources=[]
def use(p):
 p=Path(p);assert p.is_file() and not str(p).startswith('/Volumes/');sources.append(p);return p
def write(name,text):(O/name).write_text(text.strip()+'\n')
def link(rel):return f'[{rel}]({R/rel})'
# Preserve earlier long handoffs without modifying them. Their status is qualified in the new index.
for src,name in [(Path('/Users/ibrahim/Documents/Coins/Zeta 3.0.md'),'Zeta_3_20261010_historical.md'),(R/'SEAGATE_DRIVE_INCIDENT_HANDOFF_2026-10-09.md','Seagate_20261009_historical.md'),(R/'zeta/HANDOFF_2026-10-05.md','Zeta_execution_20261005_historical.md'),(R/'zeta/frozen/zeta_20261004_v1/RECONSTRUCTION.md','Frozen_research_reconstruction_historical.md')]:
 shutil.copyfile(use(src),O/'legacy'/name)
for rel in ['zeta/AGENTS.md','zeta/research/FROZEN_CURRENT.json','zeta/research/downside_v3/README.md','zeta/research/execution_aware_v2/README.md']:
 shutil.copyfile(use(R/rel),O/'evidence'/Path(rel).name.replace('README.md',('downside_v3_README.md' if 'downside_v3' in rel else 'execution_aware_v2_README.md')))
for folder,names in {
 'genesis_postswap_label_audit_20261013_v1':['PROTOCOL.json','CONTROL.json','COMPLETE.json','label_audit.png'],
 'relabel_local_availability_20261013_v1':['REPORT.json','INVENTORY.json','LOCAL_DB_MATCHES.json','RAW_SPOOL_MATCHES.json'],
 'genesis_matched_devrate_20261012_v1':['OUT_OF_TRAINING_CLASSIFICATION.json','DEVELOPMENT_CUTOFFS.json'],
 'genesis_devrate_sensitivity_20261013_v1':['RESULTS.json','DEVELOPMENT_CUTOFFS.json'],
 'genesis_pnl_reconciliation_20261012_v1':['CONTROLLED_ACCOUNTING.json'],
 'genesis_ticket1_cost_attribution_20261012_v1':['REPORT.json'],
 'fee_field_verification_20261012_v1':['REPORT.json'],
 'zeta_3_20261010_reduced_v1':['VALIDATION_REPORT.json','TRAIN_MATRIX_PARITY.json','COMPLETE.json']}.items():
 for name in names:
  p=use(G/folder/name);dest=O/'evidence'/folder;dest.mkdir(exist_ok=True);shutil.copyfile(p,dest/name)
label=read(use(G/'genesis_postswap_label_audit_20261013_v1/REPORT.json'))
# Full reports contain many trade rows and input hashes; copy aggregate summaries for off-device readers.
label_summary={k:v for k,v in label.items() if k not in ['books','input_hashes']};label_summary['books']={k:{a:b for a,b in v.items() if a!='records'} for k,v in label['books'].items()}
(O/'evidence'/'LABEL_AUDIT_SUMMARY.json').write_text(json.dumps(label_summary,indent=2))
gap=read(use(G/'genesis_label_return_gap_20261013_v1/REPORT.json'));(O/'evidence'/'LABEL_RETURN_GAP_SUMMARY.json').write_text(json.dumps({k:v for k,v in gap.items() if k not in ['books','input_hashes']}|{'books':{k:{a:b for a,b in v.items() if a!='records'} for k,v in gap['books'].items()}},indent=2))
write('00_START_HERE.md',r'''
# Zeta full agent handoff

Prepared October 13 2026. Canonical repository: `/Users/ibrahim/anon_code/kill_trenches`. The conversation's working directory is often `/Users/ibrahim/Documents/Coins`; that is not the implementation root.

## Current conclusion

Zeta has no established live profitable policy. The recent fair, corrected $1/$100 Genesis simulations are negative. More importantly, an October 13 audit established a mismatch between the historical swap-average prices used to label training examples and the post-transaction pool prices available for our purchase. On the same completed trades, correcting the label price basis brings apparent +20% first-touch success from roughly 73–76% down to roughly 35–37%, closely matching the 35–37% actual simulated trading win rate. Existing PnL is unchanged by that audit. No corrected-label model has been trained.

The user accepted the need to correct the target and authorized an audit and a local-data availability check. The audit completed across all 1,000 Genesis coins and 3,967,655 active decisions. The availability check found that all 4,992 training, 468 development, and 963 evaluation feature caches and old severity summaries exist locally, but full verified post-transaction pool histories for those cohorts do not. The 1,000 local Genesis tapes overlap none of those retained cohorts. Corrected retraining is blocked by missing verified source histories, not by missing LightGBM or a missing feature matrix.

## Nonnegotiable current boundary

**Do not touch the external hard drive.** The latest user prohibition includes reads, writes, mount checks, probes, repairs, surface scans, and preparation. Its historical path is `/Volumes/Seagate Backup Plus Drive/ML`; that string is an evidence reference, not a path to inspect. Do not follow symlinks into it. The disk also contains priceless family photos outside ML. Documentation, local analysis, or retraining discussions do not revoke this prohibition.

Preserve original models, labels, completed simulations, protocols, frozen Zeta, Genesis, Zeta 2, unrelated processes, wallet state, and secrets. No live trading, model fit, cutoff change, external API request, or storage recovery is authorized by this handoff request. Historical commands identify past work; they are not a queue to restart. Do not launch automations or old supervisors automatically.

## Read this bundle in order

1. `01_RESEARCH_AND_MODEL_HISTORY.md`: original strategy, failed target proposals, Zeta 2, Zeta 3 weighting, scopes, metrics, and development selection.
2. `02_SIMULATION_FEES_AND_EXPERIMENTS.md`: why answers changed, accounting versions, liquidity, concentration, bankroll curves, execution rules, fair comparisons, costs, and fee checks.
3. `03_STORAGE_AND_MAC_INCIDENT.md`: detailed evidence, user constraints, read/check failures, exclusions, Mac hangs, and uncertain causes.
4. `04_TARGET_AUDIT_AND_RETRAINING_BLOCKER.md`: latest target discovery, exact audit results, control checks, local inventory, and conditional next steps.
5. `05_ARTIFACTS_AND_EXPERIMENT_LEDGER.md`: verified local paths, runner names, source map, and automatically extracted result ledger.
6. `legacy/`: complete earlier long documents, retained verbatim for chronology and details. They are historical, not automatically current authority.

`evidence/` contains copies of selected aggregate reports, policy thresholds, checks, and the latest chart. An agent without this computer can read the bundle's documents and aggregates without opening repository paths. Raw features, models, complete trade records, and transaction tapes are not duplicated in the bundle. Absolute paths identify the original evidence for an on-device agent.

## Critical interpretation corrections

The October 10 legacy Zeta 3.0 report contains positive snapshot-replay results, including +$836.81 at $10/$1,000 and larger proportional-size profits. These are superseded as strategy evidence by later same-snapshot sequential-fill corrections. Do not resurrect them as the current expected return.

The old Seagate October 9 report said NTFS corruption was not established at that point. Later user-supplied read-only Paragon checker output reported a dirty filesystem and problematic metadata attributes. The newer storage document distinguishes that finding from the still-unproved hardware/root cause.

A binary barrier win is not a profit contract. A −10% trigger is not a guaranteed −10% realized loss. Weighted classifier scores are not calibrated win probabilities. A saved `COMPLETE.json` establishes completion of that computation and its recorded checks, not live profitability or a physically exact counterfactual market.

Historical 74–81% classifier precision and approximately 36% trading win rate are not comparable without scope, price basis, and weighting. The audit compared original and corrected labels with outcomes on identical trades. The corrected 93% conditional win fraction among hindsight-positive labels is NOT a newly trained model's precision.

## Authorization and proposed next work

The latest completed actions are the target audit, local availability check, and this documentation. User intent is to fix the target before another model improvement effort. No full corrected training run has been authorized or started in the latest exchange.

A next agent may explain the established defect, inspect local evidence, and plan a conservative revised protocol. To actually retrain, first establish a verified local source for chronological pool prices for the appropriate training/development/evaluation cohorts and exact alignment with decision features. Reusing old execution-outcome summaries is not equivalent to reconstructing a new first-touch path. Recovering the external drive requires a separate explicit change to the no-access boundary; do not infer it from the desire to train.

Genesis is already exposed. The user correctly noted that recent work mainly fixes mechanics rather than hyperoptimizing on Genesis, and development signal-rate cutoffs were selected outside Genesis. Do not repeat generic overfitting warnings instead of solving the concrete defect. Fresh confirmation comes after coherent labels and execution assumptions, but the exposed diagnostic cannot itself prove generalization.

## Communication and workflow

Be concise in chat and detailed in requested documents. Explain concepts with concrete price examples. The user is frustrated by unexplained changing results, repeated speculative cable advice, unnecessary confirmation, long silence, and partial answers. Own previous engine/target mistakes. State what is measured, simulated, inferred, superseded, or unknown.

Use local `.venv-ml/bin/python` for analysis and fitting when specifically authorized. Do not resolve the virtualenv interpreter symlink. Earlier `.venv-rl` has preparation dependencies but no LightGBM; mixed OpenMP runtime failures were a separate historical issue. Read `zeta/AGENTS.md`, `zeta/README.md`, `research/FROZEN_CURRENT.json`, and `research/LIVE_PILOT_PLAN_2026-10-05.md` before implementation changes. The pilot document contains historical live limits, not permission to trade now.

Do not assume saved PIDs survived restarts. If asked to monitor a running process, verify the exact command, recorded PID, advancing artifact state and errors before resuming. Old heartbeat instructions required five-minute pulses and no duplicate jobs. Those instructions are history, not authorization to resume completed/blocked experiments now.

## Suggested next agent prompt

Read all documents in `/Users/ibrahim/anon_code/kill_trenches/zeta/handoff/20261013_full_context`, starting with `00_START_HERE.md`. Preserve current no-external-drive access and all completed artifacts. The latest result is a verified mismatch between swap-average label prices and post-transaction pool prices, with corrected-label retraining blocked by missing verified local histories for 4,992/468/963 retained coins. Use the saved label audit and local inventory before proposing new runs. Do not restart old jobs, repair storage, tune cutoffs, train on Genesis, or trade as a side effect. Explain the next concrete dependency and distinguish established findings from possible improvements.
''')
write('01_RESEARCH_AND_MODEL_HISTORY.md',r'''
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
''')
write('02_SIMULATION_FEES_AND_EXPERIMENTS.md',r'''
# Zeta simulation fees and experiments

## Why the replay conclusions kept changing

There were multiple different kernels. Accounting checks proved arithmetic reconciled inside each version; they did not prove that version was a realistic counterfactual. The agent previously overstated what those checks settled. Keep version identity beside every result.

First overlay version repeatedly loaded new historical reserves and added accumulated hypothetical token/SOL deltas from our orders. It could create negative combined reserves incompatible with the recorded historical trajectory. Rejected sells were then retained indefinitely after a single attempt, producing artificial unresolved inventory and capital lockups. The audit reconstructed 981 unresolved positions across 18 books; every failure was `Shared overlay incompatible with historical reserves`, rather than proof of physical pool exhaustion. Historical unmodified pools could quote those inventories, but those independent quotes were not consistent replacement fills. Larger tickets worsened the artifact, so early $5 failures were not evidence that $5 universally moves a healthy deep pool too much.

The simple replacement priced each hypothetical buy and sell independently against the latest recorded pool snapshot. It removed negative overlay reserves and persistent exit abandonment, but independent simultaneous fills could reuse the same liquidity repeatedly. It also discarded own-order effects. No exits required retry in those completed replacement books; the implementation retained explicit retry behavior for nonfillable exits. A quoted fill, a submitted failed sell, and an unsent invalid quote are different and must not receive invented fees.

The later corrected kernel shares mutated reserves among our sequential fills against the SAME recorded transaction state. Our buy removes tokens and ADDS physical SOL (net input plus retained LP fee). Our sell adds tokens and removes physical SOL net of retained LP fee. It prevents 100 same-state sales all receiving the first sale's output. A subsequent historical state resets the approximation to the newly observed pool state. That reset still discards persistent own impact; it is not a fully reconstructed market with other traders responding to our orders.

Local tapes contain reserve snapshots, times, fee rates, and historical swap-average prices. They do not preserve all historical order amounts needed for exact sequential counterfactual reconstruction in the tape arrays. Original raw source transactions would contain more information but are not locally available for all coins. Do not invent order amounts from market cap or assume liquidity is universally proportional to market cap.

## Controlled accounting reconciliation

Same fixed strategy and inputs, $10/$1,000 equal_coin, approximately $1,345.23 difference between old optimistic and corrected books:

| Accounting diagnostic | Net PnL |
|---|---:|
| Independent buys and sells | +$836.81 |
| Sequential buys only | +$324.77 |
| Sequential sells only | −$499.38 |
| Sequential buys and sells | −$508.43 |

Order-averaged attribution assigned −$260.54 to buy mutation and −$1,084.69 to sell mutation, including downstream admission/cash interactions. These are ablations, not independently executable policies. Direct sell sequencing on the new cohort explains −$414.89; remaining changes include which trades enter, quantities, trigger timing and cash availability.

All 3,480 new fills were independently recomputed. For one H8mr coin, 96 same-state sells faced $8,797.62 physical quote plus $1,792.74 virtual quote: independent proceeds $1,244.71 versus shared sequential $1,113.74, a $130.97 overstatement. Sixteen own buys in another checked batch added $158.42 SOL-side value, raising physical quote from $8,536.64 to $8,695.05; buys were not removing quote liquidity.

More rejected buys can follow because preceding own buys increase quote cost and reduce token output relative to the original signal quote. A 1% minimum-output constraint then fails. The earlier comparison reported failed buys increasing from 349 to 2,909; retain the relevant run scopes before reusing that count. A submitted failed buy pays its network fee; it does not pay a successful AMM trade fee. Cash and admission changes mean ticket-size books need not have equal trade counts even with the same model signals.

## Pool state and integer execution math

Use the latest known historical state at or before execution time, not the next future swap. Each pool stores raw token reserves, physical quote lamports, recorded virtual quote, LP/protocol/creator/cashback basis points. Prices and raw amounts must preserve token decimals and order. Decode validates event arithmetic, then takes physical balances from actual postTokenBalances. Unknown/invalid states are not filled by assumption.

For buy budget C, net input is integer C*10000/(10000+total fee bps), adjusted for ceiling-rounded fee sums. Token output uses constant-product raw integer arithmetic with the one-lamport exact-quote rounding term. Spend is net plus LP/protocol/creator/cashback fees; deposit to physical quote is net plus LP fee. For a sell, gross quote is reserve*tokens/(base+tokens); debit is gross less retained LP fee; wallet proceeds are gross less all AMM fees. Physical quote must cover debit even when virtual quote affects the marginal curve.

AMM fees are already embedded in token output and sell proceeds. CashBook separately applies submission fees. Do not subtract 2.4% again from a net return. Fee rate allocations such as protocol buyback share or routed creator holder rewards are not extra charges.

## Shared replay assumptions

Use $1/$100 when comparing the latest matched-rate policies. Ticket-size sensitivity also explored $5/$100, $5/$500, $10/$1,000, $20/$30/$40/$50 with $1,000, and proportional $20/$2,000 through $50/$5,000. Initial cash and acquisition cap are explicitly separate concepts even when equal. Maximum global pending plus open positions is 100; pending orders reserve capacity.

Buy delay proxy 0.8641496000036729 seconds and sell 0.9009818556034459 seconds came from live session 80319 successful detection-to-confirmation observations. They are fixed proxies, not calibrated total feed-to-chain latency or its tails. Historical timestamps have whole-second resolution; later transaction ordering resolves equal-second records but cannot locate our subsecond fill exactly. Feed delay was not independently calibrated. Only 6/5/5 closed trades changed recorded snapshots in the recent cost attribution, so a small observed latency effect is not proof real latency is harmless.

Barriers in the current simulation still trigger from historical swap-average marks relative to actual spent/tokens entry cost, with +20%/−10% and 300 seconds from actual modeled fill. Sale proceeds use pool reserves. That trigger-mark versus executable pool quote mismatch is separate from the original training label anchor and remains a reason upper-trigger exits can lose. The post-swap label audit did not change this existing simulator or its PnL.

Network fee assumption: 10,000 lamports per submitted transaction, successful or modeled on-chain failure. A cancelled unsent order has no invented fee. Standard ATA deposit 2,039,280 lamports per new coin is locked refundable capital, not a permanent PnL fee. Existing-account and standard ATA scenarios are distinct books, not different classifiers. Account closure/refunds were not modeled in those ATA sensitivities; do not call them realistic managed account cleanup. Deposits can reduce spendable cash and change later admissions without changing trade-return economics directly.

Historical entry-day FX converts each trade's SOL PnL; chart USD equity uses fixed initial FX of $105.07/SOL in recent runs. Daily entry FX values include $100.25/$101.95/$105.07. Do not silently compare different dollar conversion conventions.

## Liquidity investigation

The user expected graduated pools to have thousands of dollars and rightly challenged treating $5 as inevitably impactful. The saved Genesis states contradicted a universal liquidity minimum. First recorded post-transaction physical SOL-side reserves across 1,000 coins:

| Physical quote USD | Coins |
|---|---:|
| Below $10 | 207 |
| $10–100 | 204 |
| $100–1,000 | 29 |
| $1,000–5,000 | 1 |
| $5,000–10,000 | 460 |
| $10,000–20,000 | 94 |
| $20,000+ | 5 |

Median physical quote $6,767.34; minimum about $0.3519. Median total physical pool value marked at spot about $15,297.53; minimum $0.7037. Total pool value, actual quote-side cash, and virtual quote are different quantities. Thin first-swap bucket losses motivated a fixed prospective physical quote floor of $1,000 at signal and arrival. The user says acquisition starts immediately after graduation; do not casually dismiss early records as hours-late data. The actual artifact establishes first recorded transaction in the saved window; exact creation/graduation semantics require the source.

LP locking does not keep SOL-side reserves constant. Heavy selling trades tokens for SOL and can reduce physical SOL available while LP ownership remains locked. Very illiquid graduation and Mayhem mode were researched later; the conversation reached a possible Mayhem explanation. This handoff does not independently verify mode identity for each low-liquidity Genesis coin. Saved liquidity-origin audit and source evidence must be used before assigning every thin pool to that cause. Do not infer a universal linear liquidity/market-cap relation.

The unfiltered $5 equal_coin book had 211 closed trades, 143 entering below $100 physical quote, median entry depth about $6.75. First-swap total-value buckets showed equal_coin below $10: 13 wins/110 losses, −$54.12; $10–100: 203/382, −$49.75. Unnormalized: 16/125, −$56.77 and 154/340, −$49.28 respectively. Those buckets are not the actual entry quote filter. A chronological rerun is required for a prospective rule; subtracting recorded thin-pool losses does not preserve the bankroll path.

Multifaceted analysis plotted universe/entry depth, win rates, return tails, trade age, age-by-liquidity, post-entry liquidity change, sizing, and profit concentration. Original graph/source directories are retained in the ledger. These are descriptive associations on already-exposed simulations, not a newly fitted causal explanation.

## Bankroll curves and concentration

The user explicitly wanted AUM(t)=cash(t)+tokens held(t)*current token price(t), rather than spendable cash, cost-book inventory, or hypothetical liquidation proceeds. MTM curves use the latest recorded token mark. Cash near zero can mean capital invested in tokens, not insolvency. Report absolute positive-dollar AUM axes (start $1,000, fall to $483), not only signed PnL. ATA deposits are separately reported capital excluded from that requested cash-plus-token formula; missing marks stay explicit.

Large drops around hours 48 and 72 prompted a lot-level concentration audit. Around hour 48, Cfyg1eye…d5pump held 100 × $10 positions simultaneously, all stopped at one timestamp for approximately −$828.13 recorded outcome. The user correctly treated this as $1,000 exposure to one coin rather than 100 independent diversified bets. Later signals can be separate entry lots with different timers but remain correlated exposure to the same underlying coin.

Earlier profits also depended on repeated entries into successful coins, with removal of top recorded contributors capable of turning remaining dollar PnL negative. Top-coin subtraction is diagnostic sensitivity, not a strategy rerun. The user did not want arbitrary per-coin caps picked to maximize Genesis returns. They asked for conservative rules: add only to winners and avoid growth that makes buys or exits difficult.

## Current conservative admission rules

`liquidity_risk_policy.py` uses the corrected same-state sequential fill kernel, retaining all historical source and earlier outputs. One pending buy per coin. To add, every open lot must be profitable after allocating estimated aggregate sell proceeds pro rata by tokens and accounting for spend, buy and sell fees. This is more demanding than a green display mark. Next-buy fee-excluded average price impact must be <=1%; all held plus newly bought tokens must have a physically fillable aggregate sell with fee-excluded impact <=1%. Check at decision and arrival. A submitted arrival risk rejection pays its submission fee. Keep $1,000 physical quote floor and 100 global pending/open limit. No arbitrary per-coin cap or fixed cooldown is introduced.

The 1% impact budget is provisional predeclared policy, not an optimized value. At strict 0.5% development signal rate, Zeta 3 impact limits never blocked entries: pending/winner gates did the filtering. Equal_coin peak five lots/coin, unnormalized six; 76/90 successful adds. This is a conservative execution experiment, not a guaranteed payoff.

## Fair model comparison and rate sensitivity

The user rejected a comparison where Zeta 1 took ten times more trades. Fixed cutoffs were selected on common development data at equal 0.5% signal rate, not Genesis profit. At $10/$1,000 with risk rules: Zeta 1 −$53.06, equal_coin −$83.51, unnormalized −$72.54. The earlier unmatched Zeta 1 cutoff around .48562 lost about $971 and was not a fair selectivity comparison.

Latest $1/$100 existing-account books, identical rules and fixed development fractions:

| Model | Dev signal rate | Net PnL | Closed trades | Trading win rate |
|---|---:|---:|---:|---:|
| Zeta 1 | 0.5% | −$3.62 | 473 | 36.4% |
| Zeta 1 | 1% | −$22.38 | 1,355 | 40.2% |
| Zeta 1 | 2% | −$97.26 | 4,024 | 36.5% |
| Equal coin | 0.5% | −$8.10 | 361 | 35.7% |
| Equal coin | 1% | −$60.97 | 2,306 | 34.4% |
| Equal coin | 2% | −$97.21 | 4,002 | 34.3% |
| Unnormalized | 0.5% | −$7.10 | 430 | 36.5% |
| Unnormalized | 1% | −$68.07 | 2,902 | 34.1% |
| Unnormalized | 2% | −$98.56 | 3,349 | 31.8% |

All 18 books including ATA scenarios verified; original six 0.5% books reproduced. Lower thresholds did not restore profit. The 2% books nearly exhausted the bankroll, so later coin participation and trade counts reflect cash constraints. The 1% Zeta 1 conditional winner/loser returns differ from the 0.5% book; do not transfer a previous break-even rate unchanged.

At 0.5%, closed coin counts 221/182/203, no unresolved positions. Minimum MTM AUM $87.91/$89.26/$90.59 and maximum peak-to-trough MTM drawdown 21.89%/22.31%/21.82%. Initial $100 minus realized entry-day USD PnL is not identical to the fixed-FX ending chart value. Locked ATA deposits around $39–46 affect cash/AUM scenarios separately.

## Fees verified against actual fields and live receipts

`fee_field_verification_20261012_v1` locally redecoded 897 successful live swap events, made no RPC requests, and verified 897/897 quote differences equal the sum of LP/protocol/creator/cashback fee fields. Wallet fill amounts match the saved live ledger; receipt meta.fee matches network charges. Eleven missing failed/expired receipts had recorded zero fee, not missing paid successful fills. The earlier live_fee_audit helper may fetch RPC and load credentials: DO NOT execute it for a local handoff.

For a saved sell, gross 3,644,356 lamports minus net 3,600,622 equals 43,734: LP 7,289 + protocol 1,823 + creator 34,622. Buyback 911 is already inside protocol 1,823. Holder rewards 34,622 are the routed creator portion. Pool_creator_fees is accumulated balance, not another individual charge.

Genesis $1 AMM fee totals divided by total entry spend are 2.325955%/2.355718%/2.324244% for Zeta 1/equal_coin/unnormalized. Initial and later live session ratios include 2.477584% (14 closed), 2.305715% (26), 2.423426% (65), 2.253439% (107), and 2.394999% (226). These support roughly 2.3–2.4% round-trip AMM cost for the observed cohorts, not a universal Solana fee. Rates often sum to 120bps or 125bps per side and vary with historical tier. Cashback historical accrual is not immediate spendable cash; the audited live receipts had zero cashback.

At flat price and 1.2% each side, the buy/sell accounting gives cost `1-(1-.012)/(1+.012)=2.3715415%`. Actual fee total divided by entry spend depends on exit notional. Successful $1 pairs plus modeled failed submissions add roughly .24–.28% network overhead. Larger tickets spread fixed network fees across more dollars but can increase impact and change admission.

Official fee pages were previously checked: https://pump.fun/docs/fees (then updated October 8 2026), https://pump.fun/docs/terms-and-conditions, and pump-fun/pump-public-docs FEE_PROGRAM_README.md. Zero-fee app advertising meant no extra frontend commission, not no underlying protocol/LP/creator or network costs. Canonical SOL pool low-tier examples were 1.25% (creator .3%, protocol .93%, LP .02%) and 1.2% (.95%, .05%, .2%), with dynamic tiers. These are historical documentation observations; browse official sources again if answering a current fee-product question.

## Same-trade cost attribution and EV

The fixed-trade decomposition holds coins, notional, signal/entry/trigger/exit times and pre-fill states fixed. It does not rerun admissions, choose a new strategy or claim a unique causal attribution. Aggregate historical marginal spot proxy PnL was +$8.7569/+$1.3265/+$4.0468. Delay effect +$.0317/+.0397/+.0397; prior own impact +$.0252/−$.0010/+.0001; individual impact −$.2062/−$.1008/−$.1288; buy fee effect −$5.5379/−$4.2550/−$4.9914; sell fee −$5.5527/−$4.2514/−$5.0361; submission including failures −$1.1400/−$.8561/−$1.0289. Final −$3.6229/−$8.0981/−$7.0986.

Gross proxy edge per completed trade was about 1.85%/.37%/.94%, inadequate against actual fees. Buy fee effect is not necessarily identical to direct buy fee because bought quantity changes future sale value. Do not add the modeled fees again after net-return statistics.

For 0.5% $1 existing-account trades, average net winner/loser magnitudes were 28.0574/17.1786% (Zeta 1), 21.6994/15.5045% (equal), 21.1820/14.7263% (unnormalized). With failed-buy overhead separately allocated, estimated break-even win rates were 38.0569/41.7636/41.1090%; +1% per completed-ticket targets required 40.2675/44.4515/43.8938%. These estimates hold conditional payoffs/failure mix fixed; raising cutoff or changing tickets can change them. The earlier 18.98% winner/−11.59% loser illustration was from a different book and cannot be reused universally.

## Remaining interpretation limits

The label audit explains most of the 74–81% old classification versus 35–40% trading win discrepancy. Fees explain negative dollar EV for the current weak gross edge, but did not flip most old-label-positive losses. Whole-second timing, historical state resets, the mark used for triggers, missing real feed latency tails, failed exits, adverse selection, and account lifecycle remain execution limitations. Current evidence does not prove live profit, a hard downside cap, or that more tuning will cure the target. The next meaningful task is coherent label reconstruction, not another Genesis cutoff sweep.
''')
write('03_STORAGE_AND_MAC_INCIDENT.md',r'''
# Seagate and Mac storage incident

## Current operating rule and why it matters

All external-drive access is prohibited. The current Zeta work uses local artifacts only. No drive read, write, mount check, driver change, repair, or probe was performed for this handoff. Family photos outside ML are irreplaceable; the user could not back up about 882GB to available storage. Do not treat this drive as disposable because the research directory can be recreated.

The user has no second computer, no replacement cable, and cannot connect directly to the Mac without the hub. Repeatedly insisting on those unavailable options frustrated them and did not isolate a cause. A future recovery discussion needs explicit user scope, realistic resources and precise evidence, rather than casually launching modifying filesystem tools.

## Device and chronology

Historical device: Seagate Backup Plus Drive / BUP Slim SL, NTFS, roughly 1.5TB, about 881.94GB used and 618.36GB free in an October 2 screenshot. Historical partition `/dev/disk4s1` and serial BCBC77F1-BC77A494. Device numbers change; never target disk4 blindly. Connected through a powered DisplayLink hub/adapter because Mac ports are USB-C. User changed USB3/USB2 ports and power outlet. Hub could stay on while drive LED went out. Sometimes USB enumerated but no usable disk appeared, sometimes volume looked mounted yet stat/open failed, sometimes a reconnect after closing the NTFS app mounted successfully.

User said the drive was about a decade old, lightly used until the past month. They reported responsible ejecting in the later incident; earlier handoff mentioned historical unplugging habits but no proven cause. Do not blame the user, infer a specific interrupted write, or say age alone establishes hardware failure.

Earlier Paragon mounting stalled; explicit authorization disabled Paragon and tested Apple's native read-only NTFS access. Some preparation resumed, but later read failures persisted. A successful fallback did not repair the media or prove Paragon was the sole cause. User hypotheses included room interference, Wi-Fi disconnects, power, and overheating. No direct evidence isolated those hypotheses.

## Exact saved failure evidence

October 9 comparison: Aug11 p001 manifest readable (682 bytes) while both stat and open on its `2026-08-11.hsp3` returned Errno5 Input/output error. Aug12, Aug13, and Aug15 sample archives each returned their first65,536 bytes during the same interval. Those successful prefixes rule out total loss of all drive access then, not corruption later in each file. Earlier intermittent failures also involved those dates.

Apple UVFSService / livefiles_ntfs.dylib logged `plugin_fsops_lookup: Error while invoking lookup vnop: Input/output error (5)`. This is below the model, label code, and archive decoder. It cannot be explained by a LightGBM objective mistake.

A Paragon ufsd_NTFS read-only comparison reproduced Aug11 stat EIO while reading an Aug13 prefix. Therefore Apple handler alone is not a complete explanation. It does not isolate media versus metadata, transport, bridge or driver interaction.

USB storage logs recorded endpoint0x81 timeout0xe00002d6 and repeated0xe0005000 pipe stalls with zero transferred bytes. These are failed transport/storage requests, not a literal cable-defect diagnosis. A first-coin restart-from-beginning read stalled on an Aug10 manifest with a30-second timeout; another first-coin pass made zero record progress. They weaken an explanation limited to a single Aug11 payload location without proving a broad hardware cause.

A five-minute interval reportedly completed131 samples,127 distinct verified records,zero failures and no USB/mount changes. Later failures returned. Fifteen18-byte USB GET_DESCRIPTOR DEVICE requests succeeded over about30seconds with no disk read/reset/detach/interface claim. Control endpoint response is different from successful bulk storage and filesystem access.

The user authenticated a64KiB raw partition-start read: `sudo /bin/dd if=/dev/rdisk4s1 of=/dev/null bs=4096 count=16`;16records read/written to /dev/null in3.265278seconds. This establishes that small region was readable then. It does not certify the disk, all metadata, or the archived files. The earlier automated raw read had been denied root permissions; user sudo success should not be confused with that initial tool failure.

A read-only remount and changing the wall outlet did not consistently cure the failure. A mounted GUI indicator and LED state are insufficient evidence that a requested file is readable. Conversely, USB response alone does not imply the partition has been enumerated/mounted. Distinguish each layer.

## Filesystem metadata checker

User-supplied command after unmount: `sudo /Library/Filesystems/ufsd_NTFS.fs/Contents/Resources/fsck_ufsd_NTFS -n /dev/rdisk4s1`. Output explicitly said Running chkntfs in read-only mode, NTFS, dirty volume, verifying1,135,609records. It reported corrupt attribute-list type0x80 and multiple data attributes, including file0x65e1 ($UGM) missing a data attribute. It printed Deleting language despite -n. That wording is not proof deletions were committed. User cancelled; no completed clean health result or successful modifying repair is established.

This materially updates the older Oct9 handoff's statement that NTFS corruption had not been established then: metadata inconsistency is now an observed concern. The check alone cannot time its origin or distinguish stored metadata damage from corrupted/unreliable reads. No evidence certifies which family photos remain intact or recoverable. A dirty flag alone is not a quantified percentage of lost files.

Later read-only Paragon probe `ufsd_NTFS.util -p disk4s1 removable readonly` stalled in state U for nine minutes. GUI showed conflicting ExFAT information against earlier verified NTFS and disabled Mount. Settings interaction timed out. Saved evidence reports no checker/repair running, no settings changes, no external writes for that probe. Driver GUI instability does not eliminate other layers.

Tuxera/Seagate alternatives and local recovery professionals near east Toronto were discussed. No successful alternate software repair, professional diagnosis, full backup or restored filesystem is established. Do not invent a completed repair from the user's request to investigate one.

## Mac stalls and local filesystem uncertainty

Commands targeting local repository paths—rg, ls, combined report write/read verification, stat, and later ps—stopped returning. Earlier process inspection showed U, an uninterruptible kernel wait often associated with I/O. At that point path resolution onto external storage and the command service versus broader kernel state were not established. A combined save-and-verify hang cannot tell whether writing failed, reading failed, or the save actually completed before verification blocked.

The user restarted/shut down multiple times, including with the drive disconnected. Responsiveness returned enough to perform local fitting/analysis. No internal SSD corruption was established; equally, no full forensic scan certified every local file. Do not say the agent damaged the Mac or that all symptoms were preexisting without evidence. Explicitly separate newly observed hangs from unproven cause.

Preparation used a10GiB local free-space floor; reduced completion reported31.08GiB free and later snapshots around30GiB. These are historical capacity readings, not current free-space or SSD health. Missing LightGBM in venv-rl, resolving a Python interpreter symlink, and prior mixed OpenMP crashes were process/environment issues distinct from OS EIO.

## Preparation recovery and exclusions

Initial strict run reconstructed original features/labels/severity and stopped on file/shard errors. A preparation-only wrapper deferred one unprepared training coin:331VycXnNDfht9YBtvuFWD1krchZKePdNehV5kobpump, original ordinal4873, Aug11p001. Existing checkpoints and PROTOCOL were preserved; fits remained blocked.

Later user authorization permitted skipping unreadable shards/integrity failures while leaving original missing coins pending. Seed blocked policies included Aug11p001, Aug13p002/p003, Aug10p008, Aug12p006, Aug17p011. Wrapper and supervisor were recorded in `progress/skip_unreadable_20261010T015914Z`; they must not be replaced by the obsolete all runner. Sustained uninterruptible waits, broad failures, five consecutive fresh I/O failures, or localspace below10GiB were pause conditions. Actual process exit had to be checked before restart.

Original preparation finished the readable pass with6,423/6,500, stage awaiting_unreadable_coins,77pending. A preserved ERROR.json reports RuntimeError invalid shard record magic; that is an archive integrity/header check failure, not in itself proof of hardware damage. Different read errors, Zstd/header/checksum failures, and unknown missing-state errors must stay distinct. Earlier43pending was an intermediate count, not final scope.

User then explicitly excluded77 rather than substituting outcomes:8train,32selection,37evaluation. Reduced training was separate and entirely local. All pending identities/day breakdowns remain in original run progress/PENDING and reduced PROTOCOL; the old preparation must never be marked full DATA_READY based on reduced completion. The training slowdown came largely from reads/decoding/hangs, not550roundLightGBM taking a day.

## What can and cannot be concluded

Model/decoder code is excluded as the cause of OS lookup EIO. Complete loss of all access is excluded for intervals with simultaneous successful reads. Apple-only explanation is weakened by Paragon reproduction. Metadata inconsistency is supported. Unreadable media, controller/bridge, power/transport/hub/cable, and software interaction remain candidates. No100%-confidence physical cause was isolated. Thousands of earlier successful reads cannot certify unseen metadata/regions or eliminate intermittency; a new failure need not mean the user triggered corruption at that moment.

Current task boundary is protection and local research, not recovery. Before any future user-authorized recovery, preserve evidence, identify the current actual device, decide data-first recovery versus modifying repair, and disclose the difference. Do not repeatedly stress-probe, remount writable, format, or run fsck fix as a routine continuation. Do not repeat unsupported certainty that it is a cable problem.

## Local evidence pointers

`zeta/execution/evidence/storage_diagnostic_20261009/`: file_comparison_20261009T225545Z.json, elimination_20261009T225955Z.json, ntfs_lookup_logs_20261009T225955Z.txt, raw_vs_ntfs_20261009T225349Z.json, paragon_comparison_20261009T231152Z.json, usb_descriptor_20261009T234803Z.json, paragon_probe_20261010T044904Z.json. The original directory also contains historical scripts; do not execute probes.

`zeta/generated/zeta_3_20261009_v1/`: PROTOCOL,ERROR,status,preparation_progress,DEFERRED_SHARD, severity/, and progress/skip_unreadable_20261010T015914Z/{launch,scope,pending,error,stall,exit,completion records}. `zeta/generated/zeta_3_20261010_reduced_v1/`: retained/excluded protocol and validated completion. Legacy documents copied in this bundle include prior failed-report-save caveats and detailed day counts.
''')
write('04_TARGET_AUDIT_AND_RETRAINING_BLOCKER.md',r'''
# Zeta target audit and retraining blocker

## Established defect

The old model predicts whether future recorded swap-average execution prices reach +20% before −10% relative to the latest completed swap's average execution price, within five minutes. The latest trader's average paid price is not the marginal price available after that trade. A large buy pays progressively higher prices along the curve. Its average can be100 while the pool left afterward is118.34, with our later small purchase around119.83 including fees. Even immediate entry cannot buy at that already-consumed average.

This is not solely movement in the0.864-second modeled delay. In the concrete checked example the signal and buy arrival had the SAME recorded state. Nor did the corrected simulation forget to apply historical swap#10: it used the post-transaction reserves. Training labels used a different reference. The gap exists before we submit a trade.

Primarily a target/measurement problem. Feature insufficiency has not been established. Historical average execution prices can still be useful inputs; they should not define available entry or future quote marks for the corrected target. Whether existing features can predict corrected outcomes is an empirical future fit, not a current result.

## Exact example

Coin Duz5NLo5cyLPFrPiocsu7Cq4ovbUg8yBhbGxvBPWpump, lot1997, signalstate10750=arrivalstate10750.

| Price quantity | Raw lamports per raw token | Relative scale |
|---|---:|---:|
| Signal-swap average | .00018932718535601663 | 100 |
| Post-swap marginal pool quote | .00022404300975784443 | 118.3364 |
| Actual modeled spent/token | .00022687805466410873 | 119.8338 |

Historical average to post-swap quote factor1.183364181623189; recorded movement during entry delay1.0; prior own mutation1.0; our fee/impact factor1.0126540208030974. Original upper first-touch delay145s; modeled net trade return−86.6311%. This single example does not describe all trades but rules out explaining its19.8% gap by our tiny buy impact or observed delay.

Across old-label-positive losing trades, median actual entry cost/token versus signal-average ratio was1.211336 for Zeta1,1.198338 for equal_coin,1.152058 for unnormalized. These ratios combine effects; do not call every gap latency. Median factors across samples should not be multiplied and presented as a median total.

## Exact old label versus trade mapping

Initial signal events are inserted before fills/MTM events, in cohort coin order and active feature-row order. Lot ID is the initial positive-signal serial. Reconstructing calls at the fixed cutoff gives `mapping[lot-1]` with exact coin, active_j, cache row, label, outcome, touch delay, score and age. Validate signal timestamp, source age, original Pool quote/token output and saved score threshold for every attempt. This eliminates the earlier mistaken claim that equal-second signals could not be matched to exact feature rows.

Original caches use historical average price calculated from net AMM quote/raw tokens. Features logreturn_since_start matches tape-price ratios after anchoring at the first active cache origin. A prior check anchored at tape.price[0] failed because first tape transaction and multi-swap reference can differ; corrected relative-ratio check passed all1,264 closed strict-rate trades with max float error2.288e−7. Do not reintroduce absolute first-price equality as a requirement.

At fixed0.5% development cutoffs, same actual completed trades:

| Model | Trades | Original positive labels | Net winners | Original-positive net losses |
|---|---:|---:|---:|---:|
| Zeta1 | 473 | 361 /76.32% | 172 /36.36% | 197 |
| Equal coin | 361 | 274 /75.90% | 129 /35.73% | 147 |
| Unnormalized | 430 | 313 /72.79% | 157 /36.51% | 161 |

Zeta1 positive labels split164wins/197losses; negatives8wins/104losses. Equal positive127/147, negatives2/85. Unnormalized positive152/161, negatives5/112. Original positive-label losers already nonpositive before AMM/network fees:185/197,137/147,150/161. AMM flips12/10/10; network flips0/0/1. Fees are critical to dollar EV, but not most of the old-positive versus trading-win discrepancy.

Labels can also touch upper before modeled entry. Counts among original positives138/361,103/274,101/313; among their losing subset82/197,63/147,63/161. These often have touch_delay0 with whole-second timing; do not claim exact subsecond causal latency from that observation. Upper-trigger losing exits also reveal swap-mark versus exit-pool divergence.

## Corrected diagnostic definition

Question: after the signal transaction has completed, does the consistent marginal pool price rise20% before falling10%, within300seconds?

For transaction state i, price=(physicalquote_lamports+recordedvirtualquote_lamports)/rawtokenreserves. Start at the post-signal-transaction state. Future marks use the SAME formula for every subsequent ordered transaction, including non-swap state observations that affect known pools. Include later transactions in the same recorded second; exclude states before the origin. Search future rows through age+300 inclusive. First upper =1; first lower =−1; no touch =0. Invalid origin or any unknown state before a first touch/timeout, or incomplete horizon, yields−100 unknown. Binary target would be outcome==1, with unknown excluded rather than labeled negative.

Diagnostic labels intentionally exclude ticket size, fees, individual/cumulative own impact and latency. This preserves a simple price opportunity question and isolates the price-reference defect. It is not a finite-size executable-net-return target and not a downside guarantee. A subsequent protocol must decide exactly how to align quiet decision rows and transactions in original training. The audit covers active decisions, not a complete corrected active-plus-quiet training matrix.

Coverage uses verified source start/end, not simply the last swap timestamp. A quiet tail is not necessarily missing data if the archived source coverage is complete. All3,967,655 active Genesis origins were known under this rule; unknown0. That finding cannot be transferred to missing training histories.

## Audit result and independent checks

All1,000 local tapes and original feature caches passed saved SHA checks and source/origin metadata checks. The batch segment-tree first-touch query passed282 synthetic/boundary checks and19,911 independent direct scans of real horizons. A separate control used old swap-average marks with the SAME query engine/order/horizon and reproduced every cached original outcome exactly:3,967,655/3,967,655. Therefore the changes are attributable to the price basis rather than aggregation or a search bug.

| Same completed trades | Original positive | Corrected positive | Net win | Old positives removed |
|---|---:|---:|---:|---:|
| Zeta1 | 76.32% | 34.67% | 36.36% | 197/361 |
| Equal coin | 75.90% | 36.57% | 35.73% | 142/274 |
| Unnormalized | 72.79% | 36.05% | 36.51% | 158/313 |

Corrected-positive trades had net wins153/164=93.29%,123/132=93.18%,144/155=92.90%. This is retrospective label/outcome agreement, NOT93% predictive precision, NOT a tradable filter known at entry, and NOT a new strategy PnL. All current trades, admissions, return values, model scores and cutoffs are unchanged.

Across the entire active corpus, original positives1,136,166 and corrected1,131,594.43,343 old positives disappear;38,771 old negatives become positive. Total prevalence barely changes. The dramatic disagreement is concentrated among selected signals/trades; do not conclude half of all corpus positives were wrong.

All called Genesis signals, equal original coin mass, at0.5% development cutoffs: original precision74.2264→57.2567%; equal_coin77.8829→59.5591%; unnormalized77.1934→57.9322%. These ALL signal values differ from admitted completed-trade values because liquidity/pending/winner gates and cash select a subset. They also differ from963evaluation classifier metrics. Preserve denominators.

Audit source directory: `/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_postswap_label_audit_20261013_v1`. Contains audit.py,control.py,present.py,PROTOCOL,REPORT,CONTROL,COMPLETE,status,run.log,coins/{mint}.npz,Audit.html,label_audit.png. Per-coin files hold active indices, old labels/outcomes, corrected outcomes, and touch-state indices. The complete report has exact closed-trade and nine model/rate comparisons plus all signal comparisons; selected aggregate copies are in this handoff.

## What this establishes and does not

It strongly explains the old-label versus actual simulated win-rate gap. It does not make existing negative PnL positive, prove another model will learn the corrected opportunity, guarantee stop-loss fills, or establish a fresh market edge. It also does not resolve the simulator's use of historical average marks for exit triggers; the diagnostic intentionally did not alter that kernel. Reconcile future execution semantics separately before treating new labels as realized payoffs.

The user asked if this really matters despite entry less than a second later. Explain average paid versus end price with the100/118.34/119.83 example. Avoid reverting to a vague all-latency explanation. The user has now asked to preserve everything for a next agent, not to fit a new model immediately.

## Local retraining availability audit

Checked local generated data, Alpha caches, data, ML folders and acquisition metadata; symlink directories skipped. NPZ schemas inspected without decompressing complete matrices. Original feature caches exist for all4,992train/468selection/963evaluation coins; compact severity summaries exist for all6,423. Features contain the old price-derived channels; severity stores worst_return,multiplier,crossing_return,one_second_mark_return,endpoint_return,crossing_age. It does NOT retain full chronological physical/virtual pool prices or reserve histories.

Zeta2 has6,500 per-coin caches covering all6,423 retained identities. They store original features/origins and six scenario-specific outcomes/status/netreturns/entry/exit/tokens/cost/proceeds/observed counts. Those conditional result summaries do NOT determine a new first-touch path, consistent future pool prices, or corrected four-second severity. Retiming/relabeling from those summaries would invent missing information.

Full decoded Genesis tapes exist for1,000different coins:zerooverlap with retained train/selection/evaluation. Older RL reserve trajectories overlap a few coins, but source completeness/order/virtual-reserve semantics/origin parity are not established; they do not supply the full cohort. Local legacy raw_page_spool window IDs matched zero retained cohort coins. Indexed exact_transactions queries by mint and original time window in both local universe.sqlite and live_stream.sqlite matched zero required source rows. Live_stream metadata includes many cohort mints but transaction rows cover an unrelated narrow time interval; mint metadata alone is not history coverage.

Other older unrelated strategy raw caches were bounded-sampled; the availability report does not pretend every historical cache/blob was exhaustively decoded or every byte nonexistent. The defensible result is insufficient VERIFIED local data for corrected training, not a metaphysical guarantee no useful fragment exists anywhere. Preserve that qualification.

Inventory: `/Users/ibrahim/anon_code/kill_trenches/zeta/generated/relabel_local_availability_20261013_v1/{REPORT,INVENTORY,RAW_SPOOL_MATCHES,LOCAL_DB_MATCHES}.json`. No external access, fit, source preparation, or RPC occurred.

## Conditional next implementation steps

First establish a verified allowed local source for the full training/development/evaluation pool paths or explicitly authorize a different principled cohort. Do not quietly train on the1,000exposedGenesiscoins because they happen to have tapes. Do not recover/archive-read the protected drive without separately changed authorization.

Define a separate corrected-target protocol, not an in-place rewrite of Zeta1/3 artifacts. Pin identity, features, coverage, causal decision origin, price formula, upper/lower/horizon, quiet-row handling, invalid states, same-second order and source hashes. If retaining severity weighting, recompute stop crossings and four-second minima on corrected paths; old severity multipliers are target-dependent. Decide baseline corrected-label fit versus weighted variants explicitly; do not add extra models merely because old instructions mentioned two variants.

Verify baseline old-label parity and revised target calculations on source data before fitting. Keep existing features initially for a clean target-change comparison; investigate feature adequacy only after the target is coherent. If future features change, freeze a separate protocol and causal audit. Select new cutoffs on development data for a predeclared policy/objective, preserving comparison signal-rate fairness. Do not treat weighted scores as probabilities.

After a specifically authorized fit, evaluate classification under the new target and replay outcomes with clearly defined trigger quotes/fees/cash/concentration. Use held-out/fresh confirmation only after mechanics are fixed. None of these steps has been executed by this handoff. Missing training paths, complete quiet-origin definition, simulator trigger consistency and empirical predictability remain open dependencies.
''')
# Source inventory with compact status labels, and raw experimental result extraction.
status_map={
 'genesis_zeta_2_barrier_20261007_v1':'Historical overlay; tape data still used; performance interpretation superseded',
 'genesis_zeta_3_20261010_v1':'Historical overlay; performance interpretation superseded',
 'genesis_top2_20261010_v1':'Historical overlay; performance interpretation superseded',
 'genesis_zeta3_cutoff_sweep_20261010_v1':'Historical overlay; cutoff-profit interpretation superseded',
 'genesis_size5_20261010_v1':'Historical overlay; unresolved-size interpretation superseded',
 'genesis_size5_bank500_20261010_v1':'Historical overlay; unresolved-size interpretation superseded',
 'genesis_unresolved_audit_20261010_v1':'Diagnostic of invalid overlay, not strategy result',
 'genesis_snapshot_compare_20261010_v1':'Independent snapshot approximation; superseded by same-state sequencing',
 'genesis_snapshot_liquidity1000_20261010_v1':'Independent snapshot approximation; superseded by same-state sequencing',
 'genesis_snapshot_ticket10_bank1000_20261010_v1':'Independent snapshot approximation; +836.81 superseded',
 'genesis_snapshot_sizes20_50_bank1000_20261010_v1':'Independent snapshot approximation; superseded',
 'genesis_snapshot_sizes20_50_scaledbank_20261010_v1':'Independent snapshot approximation; positive sizing results superseded',
 'genesis_overlap_policy_20261012_v1':'Same-state sequential fill comparison; unrestricted concentration risk',
 'genesis_filtered_sizes_20261012_v1':'Same-state sequential fill size books; see ledger',
 'genesis_liquidity_risk_policy_20261012_v1':'Conservative policy, prior unmatched model selectivity',
 'genesis_zeta1_zeta3_risk_compare_20261012_v1':'Before fairness correction; compare development activity',
 'genesis_matched_devrate_20261012_v1':'Fair 0.5% development rate, $10/$1000, risk rules',
 'genesis_matched_devrate_ticket1_20261012_v1':'Fair 0.5% development rate, $1/$100, risk rules',
 'genesis_devrate_sensitivity_20261013_v1':'Latest 0.5/1/2% development rates, $1/$100, risk rules',
 'genesis_pnl_reconciliation_20261012_v1':'Accounting diagnostic; ablations not independent strategies',
 'genesis_ticket1_cost_attribution_20261012_v1':'Same-trade price layers; not a rerun',
 'genesis_label_return_gap_20261013_v1':'Exact origin/label versus return diagnostic',
 'genesis_postswap_label_audit_20261013_v1':'Corrected-target diagnostic; no fit/no PnL change'}
ledger=[];artifact_rows=[]
# Exclude raw trade detail files; preserve aggregate results when found at depth<=4.
for folder in sorted([p for p in G.iterdir() if p.is_dir() and not p.is_symlink() and (p.name.startswith('genesis_') or p.name in ['zeta_3_20261010_reduced_v1','zeta_3_20261009_v1','zeta_v2_setup','liquidity_analysis_20261011_v1','liquidity_origin_audit_20261011_v1','fee_field_verification_20261012_v1','relabel_local_availability_20261013_v1','mark_to_market_20261012_v1','bankroll_paths_20261012_v1'])]):
 important=[n for n in ['PROTOCOL.json','RUN_PROTOCOL.json','RESULTS.json','REPORT.json','SUMMARY.json','COMPLETE.json','ERROR.json','status.json','INDEPENDENT_VERIFICATION.json','VERIFICATION.json'] if (folder/n).is_file()]
 artifact_rows.append({'path':str(folder),'status':status_map.get(folder.name,'Supporting evidence; inspect specific protocol/result scope'),'root_files':important})
 for p in folder.rglob('*'):
  if not p.is_file() or p.is_symlink() or p.name.lower()!='results.json' or len(p.relative_to(folder).parts)>4:continue
  try:d=read(p)
  except Exception:continue
  use(p)
  def extract(v,name):
   if not isinstance(v,dict):return
   if any(k in v for k in ['realized_net_usd_entry_fx','realized_net_usd','net_pnl_usd','realized_net_sol','closed_trades','win_rate']):
    ledger.append({'run':folder.name,'book':name,'source':str(p),'status':status_map.get(folder.name,'Inspect protocol; supporting comparison'),'metrics':{k:w for k,w in v.items() if k in ['model','scenario','cutoff','development_rate','ticket_usd','initial_cash_usd','realized_net_usd_entry_fx','realized_net_usd','net_pnl_usd','realized_net_sol','ending_cash_sol','deposits_sol','closed_trades','closed_coins','win_rate','average_winner','average_loser','unresolved_positions','unresolved_cost_usd','network_fees_sol','counts','minimum_mtm_aum_usd','maximum_mtm_drawdown_pct','max_pending_open_per_coin','max_pending_open_total']}});return
   for k,w in v.items():
    if isinstance(w,dict):extract(w,name+'/'+k)
  extract(d,str(p.parent.relative_to(folder)))
(O/'EXPERIMENT_LEDGER.json').write_text(json.dumps(ledger,indent=2));(O/'ARTIFACT_INDEX.json').write_text(json.dumps(artifact_rows,indent=2))
intro=r'''
# Zeta artifacts and experiment ledger

All original paths in this document are beneath `/Users/ibrahim/anon_code/kill_trenches` unless explicitly stated. Historical commands identify reproducibility entry points; do not run them without a current authorized task. This bundle retains aggregate evidence without raw wallet/secret files or the huge dataset.

## Core implementation and source locations

| Purpose | Source |
|---|---|
| Original features and labels | zeta/generated/zeta_scale_20261003_v1/coins; zeta/research/scale.py; alpha/barrier_lightgbm/labels.py |
| Genesis feature caches | zeta/generated/zeta_unseen_20261004_v1/coins |
| Genesis decoded tapes | zeta/generated/genesis_zeta_2_barrier_20261007_v1/tapes |
| Zeta3 severity construction | zeta/research/downside_v3/run.py and core.py; zeta/generated/zeta_3_20261009_v1/severity |
| Local reduced fits | zeta/research/downside_v3/reduced_fit.py; zeta/generated/zeta_3_20261010_reduced_v1 |
| Pool integer arithmetic and historic decoding | zeta/research/execution_aware_v2/pool.py and pipeline.py |
| Same-state sequential pool replay | zeta/research/downside_v3/policy_overlap_compare.py, EpochPool |
| Conservative winner and impact admission | zeta/research/downside_v3/liquidity_risk_policy.py |
| Common-development fair cutoffs | zeta/research/downside_v3/matched_devrate_compare.py; development_rate_sensitivity.py |
| Latest target and quote diagnostic | genesis_postswap_label_audit_20261013_v1/{audit,control,present}.py |
| Exact signal-to-lot mapping and price decomposition | genesis_label_return_gap_20261013_v1/{analyze,explain}.py; ENTRY_PRICE_GAP.json |
| Fee fields and receipts verification | fee_field_verification_20261012_v1; execution/evidence/live_fee_audit_20261010/receipts |
| Raw live ledger | zeta/execution/runtime/live/ledger.sqlite, READ ONLY if needed; never load wallet config |
| Latest local source availability | relabel_local_availability_20261013_v1/REPORT.json and inventories |
| Historic engine/live implementation | legacy/Zeta_execution_20261005_historical.md; zeta/execution/*.md |

The exact module filename for a comparison should be verified locally before invocation; do not infer it from a report folder. All matching runner files are listed below. `.venv-ml/bin/python` is the verified analysis/fit environment. `.venv-rl` lacks LightGBM; never resolve the Python symlink to its system target.

## Tape and mapping schema

`tapes/{mint}.npz`: times(int64 relative seconds),pools(int64 N×7),valid(bool),market(transaction state indices with decoded swaps),prices(float64 last swap-average price),signal_state(active feature origin state indices),signal_age(active ages). Pools columns: base raw token, physical quote lamports, virtual quote lamports, LP/protocol/creator/cashback bps. `.json` pins mint, historical FX, source start/end, tape SHA, audit, raw_digest_verified and signal_origin_verified.

Genesis predictions are full original feature-row order, including quiet rows. Filter k==0 to match signal_state; maintain original cohort order. Lot ID is initial signal-event serial, not an arbitrary chronological fill counter. The label audit uses exact saved mapping and independently verifies origin ages.

Genesis original predictions SHA:6b90f42a071686ecd1561cc50807cbc507bd3d5003c90d1ecce71acee3845d8e. Equal prediction SHA:56d6e79ebd566eb61bbb4421f5d966699689426102999f26ba6872c11bd38546. Unnormalized:0cc21e722f86d529fe8edad40e2948941aa5c79182afe09122d81de2148f4ab0. Model hashes are in research document and protocol copies. Assert current hashes before any future run rather than trusting a filename.

## Graphs and descriptive reports

`liquidity_analysis_20261011_v1/Liquidity analysis.html`: 01_liquidity_universe,02_entry_depth_outcomes,03_trade_age,04_age_liquidity_heatmap,05_tails_concentration,06_sizing,07_liquidity_change_execution PNGs plus SUMMARY/JOINED_RECORDS/INPUT_HASHES. `genesis_first_swap_liquidity_20261010_v1/REPORT.json` covers first states. `liquidity_origin_audit_20261011_v1` concerns origin diagnostics.

`mark_to_market_20261012_v1`, `bankroll_paths_20261012_v1`, and `liquidation_equity_20261012_v1` contain earlier equity explorations. The user settled on cash+tokens×current mark, not hypothetical liquidation. Use newest curve definitions, not a chart merely because it has equity in the name. `genesis_filtered_sizes_20261012_v1` contains absolute/normalized charts for all 12 ticket/bankroll pairs under sequential fills. `genesis_devrate_sensitivity_20261013_v1/Comparison.html` and comparison.png contain the latest fair-rate books. Latest label chart is copied into evidence and displayed in original Audit.html.

## Historical experiment identity

The automatically extracted ledger below contains saved result fields, not recomputed new simulations. Multiple rows may refer to root and sub-book copies of the same result. Status labels distinguish superseded kernels; never sum overlapping books or compare account scenarios as independent datasets. Full numerical fields are in EXPERIMENT_LEDGER.json; ARTIFACT_INDEX.json lists original run folders and root checks. The legacy October10 document includes full first-generation sizing/ATA/trade-count tables and earlier live-loss context.
'''
runner_names=sorted(p.name for p in (R/'zeta/research/downside_v3').glob('*.py'))
intro+='\n## Research runner filenames\n\n'+', '.join('`'+n+'`' for n in runner_names)+'\n\n## Verified artifact folders\n\n| Folder | Interpretation | Root evidence |\n|---|---|---|\n'
for a in artifact_rows:intro+=f"| [{Path(a['path']).name}]({a['path']}) | {a['status']} | {', '.join(a['root_files'])} |\n"
intro+='\n## Saved numerical portfolio ledger\n\n| Run and book | Net USD entry day FX | Closed | Coins | Win rate | Unresolved |\n|---|---:|---:|---:|---:|---:|\n'
for item in ledger:
 m=item['metrics'];usd=m.get('realized_net_usd_entry_fx',m.get('realized_net_usd',m.get('net_pnl_usd')));wr=m.get('win_rate');intro+=f"| {item['run']} / {item['book']} | {f'{usd:.4f}' if isinstance(usd,(int,float)) else 'not recorded in this field'} | {m.get('closed_trades','—')} | {m.get('closed_coins','—')} | {f'{wr*100:.2f}%' if isinstance(wr,(int,float)) else '—'} | {m.get('unresolved_positions','—')} |\n"
write('05_ARTIFACTS_AND_EXPERIMENT_LEDGER.md',intro)
# Preserve exact recorded settings/identity in a compact JSON appendix.
spec=read(use(G/'zeta_3_20261010_reduced_v1/PROTOCOL.json'));(O/'evidence'/'MODEL_SETTINGS.json').write_text(json.dumps({k:spec.get(k) for k in ['features','parameters','rounds','variants','weight_formula','scope_counts','original_scope_counts','exposure','cutoff_objective']},indent=2))
# Include exact exclusions by identity/day without duplicating the huge full cohort protocol.
(O/'evidence'/'EXCLUDED_COINS.json').write_text(json.dumps(spec.get('excluded_coins',[]),indent=2))
for p in (R/'zeta/execution/evidence/storage_diagnostic_20261009').iterdir():
 if p.is_file() and p.suffix in ['.json','.txt']:
  dest=O/'evidence'/'storage_diagnostic_20261009';dest.mkdir(exist_ok=True);shutil.copyfile(use(p),dest/p.name)
# Supplement historical hold-time and liquidity evidence, retaining superseded-kernel scope.
for rel in ['mark_to_market_20261012_v1/HOLD_TIMES.json','mark_to_market_20261012_v1/DROP_ATTRIBUTION.json','liquidity_analysis_20261011_v1/SUMMARY.json','genesis_first_swap_liquidity_20261010_v1/REPORT.json']:
 p=use(G/rel);dest=O/'evidence'/p.parent.name;dest.mkdir(exist_ok=True);shutil.copyfile(p,dest/p.name)
hold=read(G/'mark_to_market_20261012_v1/HOLD_TIMES.json');drops=read(G/'mark_to_market_20261012_v1/DROP_ATTRIBUTION.json')
with (O/'02_SIMULATION_FEES_AND_EXPERIMENTS.md').open('a') as f:
 f.write('\n## Historical hold times and drop attribution\n\nThese measurements belong to the superseded independent-snapshot $10/$1000 equal-coin book, not the latest conservative $1 comparison. Preserve them as the reason concentration management was investigated; they are not validated current payoffs.\n\n| Executed holding time | Trades | Percent |\n|---|---:|---:|\n')
 for b in hold['distribution']:f.write(f"| {b['holding_time']} | {b['trades']} | {b['percent']:.2f}% |\n")
 f.write(f"\nAll {hold['summary']['all']['n']} closed trades: median hold {hold['summary']['all']['median_seconds']:.2f}s, mean {hold['summary']['all']['mean_seconds']:.2f}s, p90 {hold['summary']['all']['p90_seconds']:.2f}s. Winners median {hold['summary']['winners']['median_seconds']:.2f}s versus losers {hold['summary']['losers']['median_seconds']:.2f}s. These are descriptive outcomes, not a rule for entry or exit.\n\n| Drop window hours | Peak AUM | Trough AUM | Main coin | Peak lots in coin | Coin MTM change | Realized closes |\n|---|---:|---:|---|---:|---:|---:|\n")
 for d in drops:
  a=d['attribution'][0];f.write(f"| {d['window_hours']} | ${d['peak_aum_usd']:.2f} | ${d['trough_aum_usd']:.2f} | {a['mint']} | {a['open_lots_at_peak']} | ${a['change_usd']:.2f} | ${a['realized_net_usd_on_those_closes']:.2f} |\n")
with (O/'01_RESEARCH_AND_MODEL_HISTORY.md').open('a') as f:
 f.write('\n## Exact original feature order\n\nThese are the frozen 24 channels. Quiet versus active weighting and causal origin alignment matter; the labels should not be rebuilt from these compressed channels alone.\n\n')
 for i,name in enumerate(spec['features'],1):f.write(f'{i}. `{name}`\n')
with (O/'00_START_HERE.md').open('a') as f:
 f.write('\n## Portable package contents\n\nThe six new documents total roughly 17,000 words, with complete historical documents contributing another roughly 23,000. The package includes selected aggregate JSON evidence, old handoffs, exclusion identities, hashes, the latest graph, and machine-readable experiment ledger. The ledger contains repeated account/model/size books and sometimes root/subfolder copies; do not treat its entry count as independent experiments. Family photos, raw tapes, features, wallets, credentials and live receipts are not copied.\n')

# Fresh process observation limited to named research runners, never print unrelated commands/secrets.
try:
 proc=subprocess.run(['/bin/ps','-axo','pid=,command='],capture_output=True,text=True,timeout=5)
 matching=[]
 for line in proc.stdout.splitlines():
  if any(' -m zeta.research.downside_v3.'+name in line for name in ['run all','reduced_fit','genesis_simulation','development_rate_sensitivity']) and 'build_handoff' not in line:matching.append(line.split(maxsplit=1)[0])
 state={'at_utc':stamp,'ps_returncode':proc.returncode,'matching_named_runner_pids':matching,'scope':'Only four historical primary module command signatures checked; not a whole-machine health audit. No task launched or killed.'}
except Exception as e:state={'at_utc':stamp,'process_check_error':type(e).__name__,'scope':'No task launched or killed'}
(O/'PROCESS_OBSERVATION.json').write_text(json.dumps(state,indent=2))
# All package documents and copied evidence get a manifest; referenced original sources get hash pins.
source_manifest={str(p):sha(p) for p in sorted(set(sources))}
manifest={'created_utc':stamp,'source_repository':str(R),'external_drive_access':False,'no_training_or_live_execution':True,'original_sources_sha256':source_manifest,'bundle_files':{str(p.relative_to(O)):{'bytes':p.stat().st_size,'sha256':sha(p)} for p in O.rglob('*') if p.is_file() and p.name not in ['MANIFEST.json','VERIFICATION.json']}}
(O/'MANIFEST.json').write_text(json.dumps(manifest,indent=2))
# Verify copied bytes and authoritative numerics used in the latest summary.
assert label['totals']['active']==3967655 and label['totals']['unknown']==0
control=read(G/'genesis_postswap_label_audit_20261013_v1/CONTROL.json');assert control['totals']['old_outcome_exact_parity']==3967655
assert abs(label['books']['equal_coin_existing_rate0.005']['corrected_positive_fraction_same_known_trades']-132/361)<1e-12
assert sum(spec['scope_counts'].values())==6423
for rel,meta in manifest['bundle_files'].items():assert sha(O/rel)==meta['sha256']
verification={'created_utc':stamp,'bundle_file_count':len(manifest['bundle_files']),'document_words':{p.name:len(p.read_text().split()) for p in O.glob('*.md')},'source_file_count':len(source_manifest),'copied_bytes_hash_verified':True,'latest_audit_counts_verified':True,'scope_6423_verified':True,'ledger_records':len(ledger),'external_access':False,'limitations':'No filesystem repair, new training, new simulation or fresh live validation. Historical legacy findings explicitly superseded where required. Local availability is lack of verified full-cohort source, not exhaustive decoding of unrelated historical caches.'}
(O/'VERIFICATION.json').write_text(json.dumps(verification,indent=2));print(json.dumps(verification,indent=2))
