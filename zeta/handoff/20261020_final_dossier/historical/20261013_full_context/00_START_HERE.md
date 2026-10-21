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

## Portable package contents

The six new documents total roughly 17,000 words, with complete historical documents contributing another roughly 23,000. The package includes selected aggregate JSON evidence, old handoffs, exclusion identities, hashes, the latest graph, and machine-readable experiment ledger. The ledger contains repeated account/model/size books and sometimes root/subfolder copies; do not treat its entry count as independent experiments. Family photos, raw tapes, features, wallets, credentials and live receipts are not copied.
