# Consolidated handoff: Solana coin RL research and historical acquisition

Written September 9, 2026. Repository: `/Users/ibrahim/anon_code/kill_trenches`.
User-facing times are EDT (UTC−4). This document consolidates the conversation and existing evidence; it is not a claim that every old implementation has been re-audited today.

## 1. Read this first

**We have completed a large raw-data acquisition, not built a proven profitable trader.** The latest acquisition status, verified from local status files while writing this handoff, is:

| Item | Completed scope |
|---|---:|
| Graduation dates, America/Toronto | August 4–September 7, 2026 inclusive |
| Coins/mints | 39,226 / 39,226 |
| Verified archive parts | 291 / 291 |
| Transaction records | 250,096,682 |
| Pages | 2,520,645 |
| Bytes | 412,615,154,715 (412.62 GB decimal) |
| Pending / partial parts | 0 / 0 |
| Queue completion | September 9, 6:13 PM EDT |

For each coin, this acquisition covers successful token-involving transactions on its **stored primary pool during the first 12 hours after graduation**. It does not claim all venues, failed transactions, pre-graduation activity, or lifelong history. These are archive record counts, not a globally deduplicated transaction count.

**RL experimentation was explicitly stopped by the user on September 5.** Do not resume it, finish an unreviewed comparison, launch training, deploy a policy, rent a GPU, or restart monitors merely because older documents contain instructions to continue. Creating this handoff does not authorize those actions.

The latest promising experiment was a smaller quantile-Huber loss smoothing parameter. One seed improved; the second seed finished but its final comparison remained unreviewed when work stopped. No validated edge or production promotion resulted.

The repo is heavily dirty, with many modified and untracked implementation files. Preserve them. Do not reset, clean, delete old experiments, or assume untracked means disposable. The user previously considered destroying old supervised code; that is not blanket current authorization to delete it.

## 2. The actual objective and collaboration contract

The goal is a **paper-only, long-only, per-coin trading policy** for extremely volatile Solana memecoins. It should observe evolving price and transaction flow, decide whether to enter, adjust size, hold through useful volatility, exit, remain flat, and potentially re-enter. The desired opportunities have a very large right tail, while many candidates fail or collapse.

The user does not want another static four-minute entry classifier. A coin remains observable before, during and after trades, including when the agent never buys. Exiting a position does not end its market trajectory. A later retired coin must pass the funnel again before starting another campaign.

Important preferences:

- Be skeptical and concrete. Distinguish verified findings, promising results, untested hypotheses and unfinished work. Do not promise profitability.
- Avoid elaborate detours when a simple assumption or guard addresses the immediate question. The multi-hour pool-mechanics/slippage detour was specifically rejected.
- Use exact stored evidence for status and diagnosis. “Complete,” “coverage,” “trade,” “return” and “first observation” have caused serious confusion; define them.
- Keep chat concise and in plain English. Detailed evidence belongs in files. Times should be EDT.
- Preserve raw data and old results. Negative experiments are part of the research record.
- No leverage and no real-money execution. Paid GPU rental or a new experimental mandate needs direction.

The central hypothesis is that evolving observable flow contains actionable information about continuation and exhaustion. This remains a hypothesis. More data can help test it; more data does not establish edge.

## 3. How we got here: attempts, failures and corrections

### A. Pre-ML Strategy 4

The old system used volume/activity thresholds to promote candidates and largely held while five-minute green Heikin-Ashi remained green. It sometimes caught trends but entered late, accepted brief exhausted spikes, reacted slowly to weakening flow, or cut winners too early when extra exit guards were tightened. This motivated learning a policy rather than indefinitely adding hand-written exceptions.

### B. LightGBM and short-horizon forecasting

Earlier models predicted short-term return/risk quantities and threshold-touch probabilities over roughly 30 seconds to five minutes. Threshold-based execution produced no entries under some settings and rapid opening/closing under others. This did not cleanly identify whether the problem was predictive information, data, calibration or execution logic. Do not retroactively claim classification itself was proven impossible.

A walk-forward validation was started and later explicitly stopped. The August 28 master handoff is historical; its pre-walk-forward status and supposedly untouched dates are not current truth.

### C. Four-minute Entry Evaluation model — retired approach

The user specified: start at the actual historical candidate time, record four minutes of detailed observations, then record only 30 minutes of price outcomes. Several problems were discovered during construction:

- Later re-probes were confused with genuine first observations. Ultimately the user required **only the first observation for each coin**, not a later complete replacement for an incomplete first one.
- Missing collection coverage was confused with genuinely quiet trading. No trades is not automatically missing data, and missing data is not evidence of no trades.
- An outcome baseline used the first post-observation minute, potentially hiding an immediate move. The agreed baseline was the final reliable observation price.
- Some historical windows ended before later expansion or failed to create an appropriate resurgence episode. “Requested window complete” did not mean complete market history.
- Late discovery could miss most of a runner. A coin can be a runner overall but offer little upside after its actual decision time.
- Manufactured-volume coins passed numerical gates. Future chart appearance alone cannot justify a supposedly causal exclusion.
- Small caches were mistaken for the full external archive; the large shards were the important source.

This dataset does not define the current RL system. Do not resurrect its four-minute/30-minute boundary as the RL episode contract.

### D. Live RL infrastructure and integrity issues

An initial recurrent paper agent and collector were implemented, along with terminal status commands. Early actions included exploration, not established skill. Missing collector heartbeats and interrupted policy episodes caused quarantine. Quarantine means evidence is not admitted as clean training data; it does not mean the token is inherently invalid.

Restart testing produced accidental optimizer steps, which were isolated. Recovery design added checkpoints, admission/optimizer ledgers and source hashes so invalid experience can be excluded and subsequent clean experience replayed. This is rollback-and-replay, not mathematically subtracting one bad gradient from current weights.

Later live-stream integrity work found that consumption-time heartbeats alone did not prove chain-time coverage through reconnects or backlog. Older live schema versions were blocked for training. Do not use a process being alive as proof its trajectories are causally valid.

The live collector was deliberately left running when diagnostics stopped. **Its September 9 process health and accumulated usable dataset have not been checked for this handoff.** Old PIDs and README claims are snapshots, not current status.

### E. Pool pricing detour, then observed-price baseline

Work on physical/virtual reserves and exact pool mechanics took too much priority. The user explicitly redirected the project toward raw observed price movements and flow, with simple costs and liquidity limits. Preserve that correction.

A genuine measurement issue still required repair: tiny 5–10-lamport trades could produce anomalous +65% to +400% price marks. The clean observed-price representation requires at least $0.01 causal USD quote value for a trade to update the representative price. All transactions still contribute to flow/activity. Material crashes are not clipped away. Zero-quote sells are not automatically interpreted as zero-price rugs.

### F. Controlled learning and bounded diagnostics

Controlled tests showed some machinery could learn under simplified conditions. Changes were then tested on real data with mixed or disappointing transfer. The next section records the meaningful results. This work was stopped, not declared successful.

### G. September acquisition sprint

The user had expiring Helius credits and authorized broad acquisition without an artificial credit cap, until completion or an actual quota error. Initial work covered stored candidates and more recent daily populations. It reused existing August 25–September 3 archives, including dates initially incorrectly described as absent.

The initial broader queue reused an information-window planner. Despite full transaction payloads, its time coverage was sampled, not continuous. This distinction was corrected after the user questioned it. The user then required continuous histories, first specifying 24 hours and then **12 hours after graduation**, including the older 20-day cohort.

The completed 39,226-coin acquisition is that corrected scope. It is not the old sampled queue being renamed.

## 4. Current design: decisions versus assumptions

The authoritative detailed design is `RL_COIN_TRADING_DOSSIER_2026-09-02.md`, qualified by the later observed-price contract and stop notice. Some README sections describe older environments; do not combine incompatible versions.

| Component | Agreed/intended design |
|---|---|
| Discovery | Jupiter five-minute trending workflow plus LaserStream monitoring of new graduates for 24 hours; first source wins, no duplicate active campaign |
| Wake gate | Market cap $120K–$7M; five-minute buy volume at least **max($10K, 0.5% of market cap)**; buy share at least 48% |
| Observation | Continuous evolving features; one-second numerical frames |
| Action cadence | Every 30 seconds, using completed available observations |
| Actions | Desired exposure 0%, 25%, 50%, 75%, 100% |
| Capital | $500 paper starting equity per coin; no leverage; shared portfolio allocator deferred |
| Memory | Recurrent network, intended to carry temporal context plus separate position state |
| Model | Two-layer 128-unit feature encoder, 256-unit LSTM, dueling distributional Q head, 51 return quantiles per action |
| Reward | Change in log marked equity; no reward clipping, invented missed-runner punishment or extra pullback punishment |
| Retirement | Five continuous minutes below $70K, or 30 continuous minutes below meaningful volume; renewed campaign requires funnel reactivation |
| Flat state | Continue observing; flat does not terminate the episode |
| Bundle input | Best causal launch-buyer/current-holdings point estimate; not proven true coordinated ownership |

Earlier conversational funnel variants used different values and sometimes “or” for volume. The later written observed-price contract uses **max**. Preserve the exact experiment config rather than silently choosing an older threshold.

The model does not need a manually assigned “runner” class to learn trading reward. Nor does recurrence guarantee useful memory. Distributional predictions do not automatically create prudent tail-risk behavior; mean-Q action choice and log-growth reward are design choices to evaluate.

Bundle estimates are approximations: same-slot buyers can include unrelated buyers; coordinated wallets can evade that fingerprint; transfers can invalidate original-wallet-only remaining-supply estimates. The user rejected arbitrary confidence scores, but a technical fetch failure must not silently become zero bundled supply. Newly acquired post-graduation pool histories alone do not supply all launch-slot or wallet-transfer evidence.

The user wanted willingness to endure ordinary pullbacks and capture exceptional winners. Reward already reflects unrealized losses/recoveries through marked equity. Additional discretionary penalties can create unwanted behavior. Profitable rapid trading is allowed; realistic costs, not dislike of churn, should determine whether it works.

## 5. Observed-price experiment contract

Read `rl_trader/OBSERVED_PRICE_BASELINE_2026-09-04.md` before touching a replay.

Current clean representation: `observed-swap-price-flow-v2`, schema `rl_features_v5_observed_price_quality`, under `data/rl_coin_agent_v6/`. Older v4 observed and curve-derived stores are not interchangeable.

The paper environment `observed-next-swap-fixed-cost-v1` fills only in a later completed second with an observed trade and positive physical reserves, before the next decision. It uses the final observed trade price in that second. This is a documented approximation, not guaranteed executable historical fills.

Initial assumptions: 0.3% swap fee and 0.5% adverse slippage per side, $0.001 network cost, and maximum per-action notional of 5% of observed quote reserves. These are experiment assumptions, not verified universal Solana costs. Frozen-policy cost sensitivity is preferable to another simulator-building detour.

Price may carry forward through **proven inactivity**, with staleness represented. Missing flow must not be interpolated. The first verified activation is not necessarily first lifetime activation if earlier coverage is absent. If data ends before retirement, treat it as a coverage boundary requiring extension or explicit censoring, not a fabricated terminal sale. Residual inventory is marked, not realized cash.

## 6. What training/evaluation actually established

These figures summarize persisted reports and the research ledger, not new experiments run for this handoff.

The main diagnostic corpus used 119 training coins and 21 repeatedly reused development coins. A previously inspected 28-coin test set and a later 64-coin validation cohort are **no longer untouched holdouts**. They cannot provide fresh confirmation for future tuning.

| Test | Finding | Conclusion |
|---|---|---|
| Learning target: 10 steps to 1 | On reused DEV, arithmetic mean improved about −5.12% to +23.76%, fills 1,640 to 293 | Promising development behavior, not proof of transfer |
| Later 64-coin frozen validation | Original mean −15.29%, one-step −9.11%; mean log return −0.3441 versus −0.3817; one-step worst −99.67% | Both lost to flat; primary log metric worsened despite improved arithmetic mean |
| E01: 20% early-entry sampling | Median first-decision inclusions increased 2–3 to 46–47; DEV log-return differences −0.5170 and +0.1625 across seeds | Mechanism worked, trading benefit inconsistent; not promoted |
| E02: compress rather than flatten return tails | Two seeds had opposite DEV effects; TRAIN worsened in both | Shelved |
| E03: target refresh every 250 rather than 2,000 updates | Opposite DEV effects; TRAIN worsened in both | Shelved |
| E04: quantile-Huber kappa 1 to 0.1 | Seed 7 DEV mean −9.25% to +3.82%; mean log −0.346953 to −0.060267; worst −99.14% to −73.28% | Promising relative improvement, still negative log return; second-seed final comparison unreviewed at stop |

The fresh-64 paired mean-log difference was about −0.03760 with a broad bootstrap interval [−0.36945, +0.25400]. There is neither evidence of reliable profitability nor proof that all possible approaches lack edge.

Other diagnostic lessons:

- Memory assays: a recent synthetic cue was learned, a three-minute delayed cue was not; five-second pooling did not fix it. This is a controlled representation/learning finding, not a market result.
- Value calibration did not establish blanket Q overoptimism before entry.
- More fills can mean many tiny same-target rebalances. Count traded dollars, costs and actual exposure, not just action/fill counts.
- Alternative replay paths found positive outcomes for 97/119 training coins; the learned policy lost on 29 of those. Hindsight alternatives are not automatically achievable decisions, but the buffer was not simply devoid of positive experiences.
- At 1,000 updates many positive transitions were never sampled; coverage improved at 4,000 but was still incomplete. Coverage alone is not profitability.
- A fixed quantile-loss assay motivated E04; it did not justify skipping real-data multi-seed confirmation.

E04 artifacts say `complete_pending_comparison`. The top STOPPED notice in the continuous-improvement handoff overrides older paragraphs saying RUNNING or “finish E04.” Do not cherry-pick seed 7, silently inspect the other seed under this documentation task, or promote a checkpoint.

Evaluation must report per-coin returns, actual exposure, entries/exits/rebalances, dollars traded, costs, peak available upside from the relevant start, drawdowns, catastrophic losses and residual inventory. Peak available upside is not policy profit. Arithmetic averages can be carried by a few winners; show mean log return, median and top-winner sensitivity too. Independent $500 coin episodes are not a simulated shared chronological bankroll.

## 7. Data inventory and exact acquisition scope

### Completed continuous corpus — preferred raw source for future work

Local control directory:

`/Users/ibrahim/anon_code/kill_trenches/acquisition_sprint_20260907/continuous_first12h`

External archive root:

`/Volumes/Seagate Backup Plus Drive/ML/raw_day_shards`

Policy naming:

`rl_continuous_primary_first12h_20260908T155907Z_<YYYYMMDD>_pNNN`

Each policy/date directory contains its HSP3 archive and `archive.manifest.json`. Use `parts.json` to resolve actual parts rather than inventing filenames. Completion manifests contain integrity/count metadata. The completed queue has no active parts.

Frozen cutoff: September 8, 2026 at 15:59:07 UTC, slot 445378296, epoch 1788883147. Per-mint interval:

`[graduated_epoch, min(graduated_epoch + 43200, cutoff_epoch + 1))`

Population: 16,993 mints from August 25–September 7, 21,055 from August 4–23, and 1,178 from August 24. The “bridge” simply filled that otherwise omitted calendar day. These are local graduation dates, not an assertion each coin was interesting or passed Jupiter.

Helius retrieval uses successful transactions involving the token on its stored primary pool within those time bounds. Extra-venue coverage is explicitly unresolved in `venue_coverage.json`; this is not an all-address/all-wallet index. A coin moving venues can therefore need additional coverage later.

All requested pages are archived, but future decoding can still expose unsupported instructions, bad metadata, duplicate records, or price-quality issues. Archive completion is a transport/coverage claim within the request, not a model-readiness certificate.

### Older sources — preserve, but do not confuse with continuity

The original August 4–23 archive used `causal_enrichment_v4_information`; later `rl_curve_source_v1` daily archives also used selected information windows. Those include early graduation coverage, windows around activity changes and controls/continuations, not every intervening minute. Full payloads and continuous time coverage are different properties.

The initial September sprint separately added candidate-history gaps and newer broad sampled archives. Its summary totals were roughly 24.39 million records / 43.93 GB. Those records overlap other policies; do not add all policy counts and call the sum unique market transactions.

Candidate acquisition retained all stored S4 candidate statuses and matching historical Jupiter mints, not just executed winners. The initial candidate population was 1,647 mapped mints. Records absent from the graduated-mint universe were exclusions, not proof of no opportunity.

Historical SOL/USD was intentionally kept simple: three samples per day, spaced eight hours apart, in `acquisition_sprint_20260907/sol_usd_samples.csv`. Use a causally preceding sample; inspect actual date coverage before assuming all 35 days are present. Do not reopen high-frequency SOL pricing as a prerequisite.

## 8. Storage, performance and safe access

Use the **large HSP3 shards and manifests**, not a recursive scan of thousands of small old cache files. Do not load the entire corpus into RAM. Use the existing archive reader/decoder in sequential bounded passes and materialize compact training trajectories.

The external disk is NTFS. Fetching was staged on internal APFS, then sequentially copied, verified externally and only then removed from matching staging. Confirm `/Volumes/Seagate Backup Plus Drive/ML/.ml_archive_root.json` and the actual mounted filesystem before any write. If disconnected, stop cleanly; do not create a replacement directory on the Mac under the absent mount path.

Three parts ran concurrently, each with 16 fetch workers. The scheduler preserved a 30 GiB internal reserve after projected remaining growth and required 15% free memory. Large parts could wait while smaller safe parts proceeded. Copying to the external drive remained serialized.

A bottleneck was durable batching latency: workers waited for write acknowledgement while a 0.5-second group-commit interval often governed throughput. The queue moved to 0.05 seconds after a bounded benchmark, without removing fsync, checksums or checkpoint-before-cursor ordering. A short matched live probe showed about 27% improvement; the much larger synthetic writer speedup was not claimed as end-to-end throughput.

Stale suspended supervisors also caused false resource reservations. Singleton fencing and stale-owner handling were added; claims were preserved, not blindly deleted. More concurrency was not assumed to yield linear speedup. Admission/durability tests and a resumed-part integrity check accompanied these changes.

Key implementation files: `ml_pipeline/sharded_spool_v3.py`, `ml_pipeline/spool_enrichment_sharded.py`, `ml_pipeline/archive_day_shard.py`, `ml_pipeline/run_external_fetch_staged.sh`, and the acquisition queue/admission/progress scripts.

**GPU transfer principle:** decode locally into compact numerical trajectories; do not upload full transaction payloads just to train. At 150 float32 features, one frame per second is 150 × 4 × 3,600 = 2,160,000 bytes per campaign-hour, roughly 2.16 MB before compression, excluding timestamps, execution metadata and other arrays. This is a sizing illustration, not a guarantee of the final schema or total dataset size. Preserve campaign boundaries, provenance, prices/liquidity and causal feature semantics alongside the arrays.

## 9. Artifact index

All paths below are relative to `/Users/ibrahim/anon_code/kill_trenches` unless explicitly absolute.

| Purpose | Path |
|---|---|
| This consolidated entry point | `CONSOLIDATED_RL_HANDOFF_2026-09-09.md` |
| Original detailed RL decisions/assumptions | `RL_COIN_TRADING_DOSSIER_2026-09-02.md` |
| Older supervised/history handoff | `MASTER_CODEX_HANDOFF_2026-08-28.md` |
| Package/infrastructure overview, some stale runtime claims | `rl_trader/README.md` |
| Observed-price contract and dust correction | `rl_trader/OBSERVED_PRICE_BASELINE_2026-09-04.md` |
| Live causal-integrity limitations | `rl_trader/LIVE_STREAM_INTEGRITY_AUDIT_2026-09-04.md` |
| Controlled-learning record | `rl_trader/CONTROLLED_LEARNING_CHECK_2026-09-05.md` |
| Frozen later-cohort evaluation | `rl_trader/FRESH_VALIDATION_2026-09-05.md` |
| Diagnostic investigation | `rl_trader/DIAGNOSTIC_INVESTIGATION_2026-09-05.md` |
| STOP notice and experiment contract | `rl_trader/CONTINUOUS_IMPROVEMENT_2026-09-05.md` |
| Detailed hypotheses, probes, failures and results | `data/rl_diagnostics/continuous_improvement_v1/RESEARCH_LEDGER.md` |
| Entry sampling final outcome | `data/rl_diagnostics/entry_sampling_v1/SUMMARY.md` |
| Return-tail screen | `data/rl_diagnostics/continuous_improvement_v1/e02_return_tail/SUMMARY.md` |
| Target-refresh screen | `data/rl_diagnostics/continuous_improvement_v1/e03_target_refresh/SUMMARY.md` |
| E04 protocol | `data/rl_diagnostics/continuous_improvement_v1/E04_SCREEN_PLAN.md` |
| E04 pending comparison state | `data/rl_diagnostics/continuous_improvement_v1/e04_loss_smoothing/status.json` |
| Earlier one-step checkpoint | `data/rl_diagnostics/real_one_step_comparison_v1/training/models/final.pt` |
| Initial acquisition scope | `acquisition_sprint_20260907/README.md` |
| Corrected continuous acquisition contract | `acquisition_sprint_20260907/continuous_first12h/README.md` |
| Frozen population/bounds; large file, query selectively | `acquisition_sprint_20260907/continuous_first12h/plan.json` |
| Frozen archive part worklist | `acquisition_sprint_20260907/continuous_first12h/parts.json` |
| Final counts and per-day progress | `acquisition_sprint_20260907/continuous_first12h/progress.json` |
| Queue completion | `acquisition_sprint_20260907/continuous_first12h/queue_status.json` |
| Scope limitation by venue | `acquisition_sprint_20260907/continuous_first12h/venue_coverage.json` |
| Durable commit benchmark/live comparison | `acquisition_sprint_20260907/continuous_first12h/commit_interval_probe.json` and `commit_interval_live_probe.json` |

The acquisition task ID was `01a07e07-6462-7603-9161-e0a2d0e36cff` (Three-day Helius data acquisition). The long original conversation ID was `01a04a40-b410-7580-9396-781d136ccd17`. Use these only if exact earlier discussion is needed; the repo and manifests are the primary operational evidence.

## 10. What remains unresolved

1. The new raw corpus has not been turned into a fully validated RL training set or used to retrain the agent. A bounded causal decoding/materialization audit remains necessary; it must not become another unbounded pool simulator project.
2. Twelve hours may end before a valid campaign retires. Do not fabricate terminal actions. Any extension policy must be explicit.
3. Primary-pool coverage can miss venue migration. Launch bundles and current-holder histories require separate evidence if retained as features.
4. The broad graduation population is not identical to Jupiter-discovered candidates. Keep discovery provenance; evaluate population relevance rather than silently mixing or deleting visually bad coins using future outcomes.
5. Holdout freshness must be rebuilt. Freeze date/mint splits and report exclusions, before inspecting outcome performance. Previously reused DEV/test/64-coin cohorts are diagnostic data now.
6. The second-seed E04 comparison remains a stopped, unfinished research step. No inference about it belongs in current performance claims.
7. Current live collector health, schema eligibility, free storage, remaining Helius balance and monitor state need fresh checks if the user asks to operate them. No old PID or credit snapshot should be repeated as current.
8. Nothing establishes that the policy can capture enough upside after detection to overcome failures and costs. This is what future bounded experiments must test.

## 11. Suggested next discussion — not automatic authorization

Ask the user whether to prioritize making a compact, auditable training corpus from the completed download or first reviewing the stopped E04 comparison. A sensible data-first path is: verify a small representative decode including quiet periods and crashes, freeze feature/execution semantics, materialize bounded sequential shards, freeze fresh chronological splits, then run a matched baseline and one justified change. Keep complete failure accounting and do not filter by future attractiveness.

Before any long run, agree on its deliverable, budget/stop condition and whether a monitor is desired. Past five-minute acquisition monitoring and stopped continuous RL authorization are not perpetual permission.

### Read-only startup checks

```sh
cd /Users/ibrahim/anon_code/kill_trenches
git status --short
jq 'del(.parts,.cohort_progress)' acquisition_sprint_20260907/continuous_first12h/progress.json
jq '{state,active,updated_at_utc}' acquisition_sprint_20260907/continuous_first12h/queue_status.json
sed -n '1,12p' rl_trader/CONTINUOUS_IMPROVEMENT_2026-09-05.md
```

Do not rerun acquisition just to answer a status question. Do not scan 412 GB merely to confirm the already persisted aggregate. If deeper integrity verification is needed, state exactly what claim it will test and perform a bounded appropriate check.

## 12. Minimal new-thread prompt

> Read `/Users/ibrahim/anon_code/kill_trenches/CONSOLIDATED_RL_HANDOFF_2026-09-09.md`. We have completed raw first-12-hour primary-pool histories for 39,226 graduated coins. Our RL model is not validated; previous continuous diagnostics were stopped. Explain the current state and propose the next bounded step. Do not restart training, acquisition or automations yet. Preserve all existing data and experiments.

