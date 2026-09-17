# Active bounded entry-sampling experiment and re-entry diagnosis

## Probe September5 16:22UTC

Uniformseed7 COMPLETE: exactly4000updates,32000chunks. Final online/target tensors
exactly equal the prior one-step final; configs and scalers identical too.
Reused DEV meanlog0.130310, meanreturn23.7584%, median7.1106%. This reproduces
the old result, NOT new evidence of edge. TRAIN meanlog0.072383.
Actual baseline first-decision median3;23/119coins had zero first-decision
gradient inclusions. Overall3615 first-inclusions are unevenly concentrated.
Entry20seed7 child9851 nowrunning,650updatesobserved; parent6946 healthy.
Entry20 initialization online/target exactly matches uniformseed7; configs and
scaler bytes match. All protected source hashes unchanged. Collector42002 alive,
52GiBfree,37%memoryfree. Separate TRAIN audit remains complete.
Final evaluation rows checked unique119TRAIN/21DEV and numeric finite.
Continue remaining3runs; no results-driven alteration or fresh test access.

## Probe September5 16:10UTC

Uniform seed7 at3618/4000 audited (3650 subsequently logged), healthy96%CPU;
parent6946/child7006 exact commands unchanged. Collector42002 alive;52GiB disk,
42% memory free. Sources match. Exact28944chunks validated, medianfirst3,
27campaigns nofirstdecision inclusions yet. New timestamped audit saved.
Strong baseline integrity check: initial.pt AND cycle0000/0001/0002 online and
target tensors exactly equal the prior real_one_step_comparison_v1 run.
run_config.json equality and byte-identical scaler.npz also verified.
Thus logging hook has not changed baseline learning through3000updates.
Still verify final equality and all4000updates after completion; paired entry20
initial/scaler checks remain pending. Separate TRAIN re-entry audit is finished.

## Probe September5 16:03UTC

Uniform seed7 at2988/4000, healthy116%CPU. Collector42002 remains active;
52GiB free disk,39% memory free. Source hashes still match protocol.
Added standalone read-only rl_trader.entry_sampling_log_audit; run with
--arm uniform|entry20 --seed7|17 (space between --seed and number).
It saves uniquely named snapshots under entry_sampling_v1/log_audits, validates
contiguous optimizer steps, finite metrics,8chunks/step, origin/end/action bounds,
and exact sampled episode list correspondence. Does not change training code.
Current baseline23904chunks: median first-decision inclusion2,31/119campaigns
stillzero,2820totalfirstinclusions heavily concentrated across campaigns.
These are actual logged counts, but partial-run results; final paired counts needed.
Separate re-entry audit/report remains complete. Four-run comparison still pending.

## Probe September5 15:56UTC

Uniform seed7 healthy, 2281/4000 updates observed. Training source hashes all
match protocol. Collector42002 alive; 52GiB free disk. No training changes.
Separate TRAIN audit complete, including REPLAY_COVERAGE.json and SUMMARY.md.
All five action alternatives occur at flat/weakening states across at least101
TRAIN campaigns; their presence does not prove sufficient or balanced learning.
Old gradient inclusion counts remain expectations because origins were not logged.
Continue four matched runs and perform final paired comparison as specified below.

## Probe September5 15:43UTC

Uniformseed7 now TRAINING (1388updates observed), not stuck in preparation.
Actual metrics are in models/training_ledger.jsonl; absence of root training_metrics
is not failure. Verified11104 logged chunks,1362 originzero, validbounds/action
lengths. Full counts by campaign/length needed after all4000updates. Parent6946,
child7006 healthy; collector42002 alive. No restart or training changes.

Re-entry audit completed119coins but summary serialization initially failed on
numpy.int64. All119 percoinJSONs survived. Fixed only audit summarizer converting
count toint; --summarize-existing regenerated RESULTS without replay or training.
This new audit file was created after sourcefreeze; training source untouched.

Audit findings:186flat-to-full states across68TRAINcoins;157(84.4%) follow negative
trailing60sreturn across65coins. Weakening subset predictedmeanlog+.05365,
Bellmantargetmean+.03512,realizedremainingmean+.14125;47positivepredictions with
negative remaining outcomes. Three immediate>50% losses. Aggregate remaining
returns positive in TRAIN means do not claim uniformly pessimistic or bad dip
buying: learned rebound behavior is plausible, not proven causal attribution.
179/186fullentry states have some clipped inputs;return_1s clipped somewhere in
the30second modelblock in169states. This is saturation evidence, not proof it
caused the bad trades. Mostclipped nextw5_price_return67,w15_price_return35.
Stayflat14909states,partial307states. Stateweighted observations are correlated;
remainingreturns include future re-entries, not standalone trade returns.

Next complete similar TRAIN replay-state/action coverage analysis and final
audit summary while matched runs finish; don't introduce additional treatments.

## Probe September5 15:35UTC

Parent6946/uniformseed7 child7006 healthy98%CPU. It is still constructing replay
and exploratory paths (1071episodes recorded), so no training_metrics.jsonl yet
is expected, not failure. Livecollector42002 active;53GiBfree,35%memoryfree.

Separate TRAIN-only audit IMPLEMENTED and running: rl_trader.train_reentry_audit,
PID7524, unifiedexec98081; outputs data/rl_diagnostics/train_reentry_audit_v1.
Uses protected PREEXISTING one-step final/scaler, all119TRAIN coins, noDEV/test.
Records full frozen-policy steps, flat-to-full/partial/stay-flat states, causal
trailing60sreturn, raw/scaled saturation, Qmeans/lowerquantiles, target-network
values, realized remaining policy logreturn and one-step double-Q Bellman target.
This Bellman target is at current on-policy full-history states, NOT exact
historical replay optimizer targets. Clearly labeled. Writes percoinJSON,
prints progress each10coins and RESULTS.json on completion; no optimizer.
Monitor memory while this and training coexist; audit usesoneCPUthread.
Next: review audit results, relate similar TRAIN replay state/action sampling
without claiming counts prove sufficiency, and summarize findings. Existing
training sources unchanged; new standalone audit doesn't alter current run.

User approved: test fairer entry sampling with exact logs, separately audit why
flat-to-full entries favor weakness. No reward modifications. No deployment.

## Running

Module rl_trader.entry_sampling_experiment; parent6946 child7006 at launch,
unified exec47692. data/rl_diagnostics/entry_sampling_v1/status.json is authoritative.
Four sequential fresh runs: uniform seed7,entry20 seed7,uniform seed17,entry20 seed17.
Each exactly4000updates, n_step1, same119TRAIN/21reusedDEV, batch8, 4cycles,
1000steps/cycle, identical exploration schedule/costs/model, original corpus/split.
Each arm shares its seed's initialization and scaler fit; verify hashes/configs
after completion. Two seeds are a limited consistency check, not strong statistics.

Only treatment:20% chunk origins forced tozero;80% uniform origins. It is an
explicit entry emphasis, not mathematically uniform transition sampling or a
forced buy. Default Trainer._choose_chunk_origin exactly preserves prior RNG.
Both arms now log sampled_chunks: episode ID, origin, total decisions,
gradient_end, gradient-region actions. Existing episode-sampling importance
weights unchanged. Entry RNG is separate seed+913, local EntryTrainer subclass;
cli.Trainer override exists only inside entry20 worker process. No live restart.
114existingtests plus2sampler tests pass. Livecollector42002 remains alive.

Final train/development JSONs and COMPLETE.json written per arm; nofresh64,
noTEST28 reading or evaluation in this experiment. Sourcehashes/protocol frozen
before launch. Do not edit training source mid-run. No budget extensions or
best-checkpoint selection. Compare all4finals, paired meanlog return primary;
also mean/median,fills,drawdown,worstloss,entry/flat/reentry behavior.

Worker failure: inspect exact logs and PID, preserve completed outputs. Wrapper
does NOT resume automatically (OUT exists). Do not rerun wrapper blindly.
Entry RNG is not checkpointed, so do NOT claim interrupted entry20 resume is
bitwise identical. Any restart must be documented, use clean separate output,
and maintain matched budgets; never silently overwrite artifacts.

## Required separate audit — pending implementation

While runs progress, audit the PREEXISTING one-step final checkpoint on TRAIN
only (data/rl_diagnostics/real_one_step_comparison_v1/training/models/final.pt,
its scaler; frozen_cohort_v1 and split_cohort_v1.json via verified_partition(train)).
Do not tune on64alreadyopened later-cohort examples. Reuse frozen greedy replay
from fresh_failure_trace, not its outcome-selected case list. Trace ALL training
flat-to-full decisions, especially with negative recent price return; record
q_means,quantile tails, raw/scaled input saturation and real subsequent returns.
Classify weakening from contemporaneous returns only; future returns are outcomes.
Compare with other entry/flat states, include counts and percoin grouping.
Check one-step bootstrapped target versus realized remaining policy return at
these states; distinguish model's future estimate from next30second outcome.
Inspect analogous TRAIN replay state/action sampling; counts alone don't establish
causal sufficiency. No new reward, policy penalty, hard gate or retraining for audit.
Document what is measured vs hypotheses, and what cannot be established.

## Completion

Verify exact logged entry inclusions (no expected-count substitution), seeds,
matching initialization/scalers/configs, sourcehashes, finite metrics,4000steps
per arm. If uniformseed7 differs from prior one-step run, explain before claiming
treatment benefit. Report findings and limits in SUMMARY.md; leave fresh
validation for later authorization. Pause monitor after all4results and re-entry
audit/report, or a concrete blocker. Do not launch another variant automatically.
