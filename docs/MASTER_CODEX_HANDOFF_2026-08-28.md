# Master Codex Handoff — Kill Trenches Research and ML Pipeline

> **Historical handoff; model direction superseded on 2026-09-02.** Read
> [`RL_COIN_TRADING_DOSSIER_2026-09-02.md`](RL_COIN_TRADING_DOSSIER_2026-09-02.md)
> first for all current ML/policy work. This document remains authoritative for
> historical data provenance, raw collection, repair, and storage. Its directions
> to continue the supervised LightGBM/fixed-horizon path are obsolete.

**Prepared:** 2026-08-28  
**Repository:** `/Users/ibrahim/anon_code/kill_trenches`  
**Purpose:** exhaustive context transfer from a roughly two-week Codex thread into a fresh thread.  
**Instruction to the next agent:** read this document before proposing changes. Then verify current process state, manifests, disk mounts, and git status locally because those are time-sensitive. Do not infer that a job is running merely because scripts or PID files exist.

---

## 1. Executive state: where the project actually stands

The project has progressed from exploratory Strategy 4/5 trading research into a causally correct, raw-first historical data pipeline, a tested-but-stopped Helius LaserStream live collector, and a multi-day tabular ML dataset with preliminary logistic and LightGBM benchmarks.

The most important current facts are:

- Historical model-ready data for **2026-08-04 through 2026-08-23** has been materialized into daily internal artifacts.
- The current pre-walk-forward review job is **finished and waiting for user review**.
- Status file: `data/ml_model/jobs/pre_walk_forward_review_v1/status.json`.
- Current status is `awaiting_user_review`.
- `walk_forward_started` is `false`.
- The deliberately untouched final holdout is **August 19–23**.
- The development split already used is:
  - train: August 4–13;
  - validation/calibration: August 14–16;
  - preliminary chronological test: August 17–18;
  - untouched holdout: August 19–23.
- LightGBM beat the logistic baseline on all 12 preliminary benchmark heads, but this is **not yet proof of profitable trading edge**. It is one chronological development test before proper walk-forward validation, costs, execution, and policy simulation.
- The historical native-SOL decoding defect was repaired across affected materializations. A total of **1,397,158 native-SOL swaps** were recovered.
- The pre-walk-forward numeric failure in logistic regression was also repaired by hardening only the logistic baseline path.
- The LaserStream live collector exists and was tested, but it is **not currently meant to be running**. Its database is `data/ml_universe/live_stream.sqlite`.
- The external Seagate archive is needed for raw reconstruction, audits, and future historical work, but it is not required merely to run the next walk-forward evaluation over already materialized internal model artifacts.
- No destructive cleanup is authorized. Old tiny-file archives remain; verified raw and model artifacts must not be deleted casually.
- The repository is very dirty: many modified and untracked files comprise the work of this project. **Do not reset, clean, checkout, or delete them.** Nothing should be assumed committed.

The immediate next decision is not “train another model blindly.” It is to review the audit and preliminary benchmark artifacts, freeze the feature/target/training policy, then explicitly authorize walk-forward evaluation.

---

## 2. User priorities and collaboration rules learned the hard way

These preferences are not cosmetic. They should govern all future work.

### 2.1 Correctness is the top priority

The user repeatedly emphasized that speed improvements are valuable only if exactness, causal ordering, resumability, and data integrity are protected. Important consequences:

- Never silently drop transactions to improve speed.
- Never invent liquidity, bundle state, USD prices, or missing fields.
- Never train on features whose historical construction differs from live serving without explicitly handling the mismatch.
- Never delete internal raw data before both the model artifact and external raw archive are verified.
- Never launch duplicate day workers.
- Never interrupt healthy workers merely because throughput is modestly below a prior run.
- Isolate failures to the affected day or stage so unrelated work continues.
- Preserve source archives and failed outputs for diagnosis unless the user explicitly authorizes cleanup.
- Treat manifests, record identities, checksums, and immutable completion snapshots as the source of truth—not log optimism.

### 2.2 Communication must distinguish facts, estimates, ceilings, and assumptions

Several avoidable trust failures came from imprecise communication:

- A planner ceiling was described as if it were an expected Helius credit bill.
- A speculative Ethernet speedup was described too confidently.
- “Fetched” was confused with “imported into SQLite” and later with “materialized into model features.”
- “Complete day” was sometimes ambiguous between raw fetch complete, model materialization complete, archive commit complete, and trained-on.
- Early ETA estimates omitted verification, NTFS metadata behavior, or downstream materialization stages.

Future reports should explicitly label:

- raw fetch complete;
- manifest reconciled;
- model-ready artifact materialized;
- external raw archive verified;
- internal raw reclaimed;
- included in a training split;
- evaluated only;
- untouched holdout;
- currently running versus merely prepared.

Never report a large cost number without showing what it is derived from and whether it is a maximum, preview estimate, actual account usage, or actual batch delta.

### 2.3 The user wants slow, inspectable ML development

The user does not want a black box assembled in one leap. Work should proceed through explicit gates:

1. define the question and target;
2. audit one real row and its causal provenance;
3. freeze a feature contract;
4. establish transparent baselines;
5. train a serious nonlinear challenger;
6. inspect calibration, prevalence, cohort behavior, and leakage risk;
7. only then run expensive walk-forward evaluation;
8. only after predictive evidence build an execution policy or RL component.

The user specifically requested a review pause before walk-forward. Honor it.

### 2.4 Domain priorities

- Volume/attention is the primary arbiter.
- Avoid arbitrary hard gates unless evidence supports them.
- Distinguish new-pair formation from later reactivation/resurgence, but the selected first model remains mixed because some low-level relationships transfer.
- A model should be recomputed continuously as state changes. It should not stamp a coin permanently “good” or “bad.”
- Predictions must be probabilistic and dynamic, suitable for repeated near-constant-time consultation by an execution system.
- The return distribution is strongly right-skewed: most coins may lose or underperform while a small minority run dramatically. Accuracy alone is misleading.
- Market regimes may change upside and downside asymmetrically. Do not assume a single uniform recency effect.

---

## 3. The original trading research context

Before the large historical ML pipeline, the project studied live and replayed Solana launch behavior through Strategy 4 and Strategy 5.

### 3.1 Strategy 4

Strategy 4 explored early runner detection, failed starts, continuation, re-entry, and exits. Recurring concepts included:

- retained displacement after an impulse;
- fresh-high or reclaim context;
- volume and transaction acceleration;
- buyer breadth and repeat participation;
- local strength versus broader rollover;
- Heikin-Ashi momentum as a state description rather than a magical signal;
- profit giveback, rug risk, and churn;
- rehydration of low-cap coins after earlier activity;
- the distinction between inherited activity and genuinely replenishing attention.

The broad lesson was that local flow can look excellent inside a larger rollover. A high score or burst is insufficient without context about whether price is making/holding new structure or merely bouncing inside decay.

### 3.2 Strategy 5

Strategy 5 was pushed toward a permissive funnel rather than a rigid gate maze:

- fixed paper position size: `$50`;
- green 1-minute Heikin-Ashi used for re-entry;
- red 5-minute Heikin-Ashi used as a stop;
- former 5-minute-green re-entry was too slow;
- cached replays were used to inspect concrete cases;
- permissive screening was preferred so the model could learn nonlinear relationships rather than the code rejecting everything in advance.

This work is context, not the current production ML model. It explains why the current feature contract contains flow, breadth, price response, and raw/HA state, and why the user strongly rejects arbitrary rigidity.

---

## 4. Building the historical universe without winner bias

The historical project was designed to look backward across **all relevant Pump.fun graduates**, not a hand-selected set of winners.

The intended high-level sequence became:

1. discover graduates/migrations;
2. construct campaign/activity windows causally;
3. fetch exact transactions for selected windows;
4. preserve raw responses in a resumable archive;
5. decode and materialize compact time-slice feature/target artifacts;
6. retain raw externally so future feature revisions do not require another Helius fetch;
7. train/evaluate from the compact artifacts rather than importing every raw transaction into a giant local SQLite database.

This avoided the central survivorship problem: training only on known runners would teach the model a distorted world. The dataset must contain the quiet failures, rugs, mediocre launches, brief rebounds, and rare runners.

“Campaign” means one contiguous activity episode for a mint, not merely an entire coin lifetime:

- the initial post-graduation launch can be one campaign;
- a coin that becomes quiet and later resurges can form another campaign.

The model is currently mixed across campaign types, while evaluation should report initial launches and later resurgences separately as cohorts.

---

## 5. Evolution of the enrichment/window policy

The project went through several policy generations because naive transaction caps and selective sampling create subtle label bias.

### 5.1 Early capped policy

An early design placed arbitrary transaction limits on each coin/window. This controlled cost but could censor exactly the most important outcomes: high-activity runners reach the cap first. That means the dataset could truncate successful trajectories and distort later targets.

### 5.2 Selective sampling / v2 concerns

A later selective policy attempted to sample activity more economically. The problem was that it could miss recoveries and create a dataset where observed behavior depended on prior activity selection. A rough 5.23M credit estimate was discussed, but it was based on a flawed understanding of billing/estimation and should not be treated as truth.

### 5.3 Complete active-window / v3

The next idea was to fetch complete transactions inside active windows with no cap, improving correctness. However, it retained too much redundant quiet/baseline activity. For August 24, a preview produced approximately:

- 30.83M transactions;
- approximately 15.41M coarse “credits” under the then-used estimator.

Those were planning estimates, not an actual Helius account bill.

### 5.4 Information-episode / v4

The chosen policy became `causal_enrichment_v4_information`:

- always include the first five minutes after graduation;
- include causal expansion, contraction, resurgence, and stable-control episodes;
- include pre/post context;
- assign `decision_eligible_epoch` so only states knowable at the decision time can be used;
- do not impose a transaction cap inside a selected episode;
- preserve exact window boundaries and ordering.

The August 24 preview was approximately:

- 3,539 selected windows;
- 18.4M transactions;
- 9.2M coarse estimated credits.

Again, these are planner estimates, not actual account usage or guaranteed batch cost.

Policy documents:

- `ml_pipeline/ENRICHMENT_POLICY.md`
- `ml_pipeline/README.md`
- `ml_pipeline/plan_enrichment_windows.py`

---

## 6. Helius pagination: the hard network constraint

The historical fetch path used Helius full transaction pages. The key limitation is serial cursor pagination inside a window:

- full transaction pages contain at most roughly 100 transactions;
- page 2 requires the cursor returned by page 1;
- page 40 cannot be requested until pages 1–39 reveal the cursor chain;
- different windows and days can be parallelized, but one window's cursor chain remains serial.

This is why a 10,000-transaction window can require about 100 dependent network round trips. Raw bandwidth is only one component; request latency and dependent pagination dominate.

Two possible future optimizations were discussed but **not implemented as the proven path**:

1. **Signature-first architecture**
   - fetch signature-only pages at up to about 1,000 signatures per page;
   - finish a much shorter serial cursor chain;
   - fetch transaction bodies independently and concurrently by signature;
   - join locally using signatures and ordering metadata.

   This needs careful benchmarking. Helius does not simply allow `getTransactionsForAddress` itself to be batch-requested in the desired way, and exact ordering, missing responses, retries, credit cost, and completeness must be proven.

2. **Compact/base64 response architecture**
   - request a more compact transaction encoding;
   - decode locally;
   - reduce network bytes at the cost of local CPU.

   Base64 decoding itself is cheap on a modern Mac relative to network and JSON parsing, but the full decoder must reproduce the required semantic fields exactly. This remained an idea, not a trusted replacement.

---

## 7. The first successful 10-day external fetch

The first proven large run covered approximately August 14–23 and used the original page-spool method.

Recorded run characteristics:

- started about 2026-08-27 01:27:42;
- finished about 2026-08-27 08:14:07;
- elapsed about 6 hours 46 minutes;
- 10 days;
- 16 workers per day;
- no global Helius credit cap;
- source data was not deleted;
- comparison figure used later: about 435,712 pages, or roughly 1,070 pages/minute averaged over the run.

This method fetched correctly and completed. Its major weakness was storage layout: enormous numbers of small `.json.zst` page files plus metadata on an NTFS external drive.

The external drive was a Seagate “Backup Plus” device mounted at:

`/Volumes/Seagate Backup Plus Drive`

The project archive root is:

`/Volumes/Seagate Backup Plus Drive/ML`

The drive is NTFS and accessed on macOS through Paragon. The small-file layout caused heavy metadata overhead. Sequential throughput figures from a speed test did not predict real workload behavior because creating, opening, statting, and later rereading hundreds of thousands of tiny files is fundamentally different from streaming large extents.

### 7.1 Ethernet detour

The user moved the laptop/dock/drive setup to Ethernet after an overconfident suggestion that the job could improve 2–4x and perhaps fall into a 10–18 hour range for a larger workload. That claim was not adequately validated.

Observed Ethernet itself was healthy and could burst far above the job's actual traffic, sometimes roughly 159–470 Mbps. Yet the job did not scale proportionally because serial Helius latency, API behavior, compression, and especially external-drive metadata operations remained limiting. The move was inconvenient and caused a costly interruption/reverification cycle.

Lesson: do not recommend physical hardware changes based on a generic speed test. First measure whether the process is network-saturated, latency-bound, CPU-bound, or storage-metadata-bound. Ethernet improved connection stability but was not the magic bottleneck fix.

### 7.2 USB confusion

At one point the user suspected the drive was accidentally connected through USB 2.0, then confirmed it was actually connected correctly through USB 3.0. The slowdown was not caused by USB 2.0. It was primarily the NTFS tiny-file workload and pipeline structure.

---

## 8. Cost-estimation failure that must never be repeated

At one point an estimate of roughly **92.6M Helius credits** was stated for the 10-day plan. This was wrong in context and alarmed the user. It arose from treating a planner/coarse ceiling as if it were expected actual usage.

The user later reported actual account usage checkpoints:

- **4,282,434 credits used so far**;
- later **6,462,796 credits used so far**.

These are account-level user observations, not necessarily isolated deltas for a single batch, but they show the prior 92.6M statement was wildly inappropriate.

Future cost communication must show:

- endpoint and billing unit;
- pages or calls observed;
- whether cached/resumed work is included;
- whether the number is a maximum ceiling or expected value;
- actual before/after account usage when available;
- confidence range.

Never multiply a raw transaction estimate by an assumed per-credit rule and present it as a bill without verifying Helius's current billing documentation and the exact endpoint behavior.

---

## 9. Why restart and verification were initially so slow

The old page-spool restart path did not have a compact trusted checkpoint. After interruption it tended to re-open, decompress, hash, or recount a huge number of existing tiny files to prove what was already durable. On NTFS, that verification could be extremely slow.

This made disconnecting the drive costly even when downloading one or two pages again would have been harmless. The right principle became:

- tolerate a very small replay tail;
- make writes idempotent by transaction/page identity;
- checkpoint frequently and atomically;
- on clean shutdown, drain current work and write a trusted compact index;
- on restart, verify only the tail and resume almost immediately;
- reserve full scans for crash recovery or explicit audits.

The user explicitly accepts downloading one or two pages again as long as downstream identity/deduplication prevents duplicated data.

---

## 10. The sharded HSP3 spool and graceful-resume architecture

The replacement storage design uses large append-only HSP3 shards with bounded queues and atomic indexes/checkpoints.

Relevant files:

- `ml_pipeline/sharded_spool_v3.py`
- `ml_pipeline/spool_checkpoint_v2.py`
- `ml_pipeline/spool_enrichment_sharded.py`
- `ml_pipeline/archive_day_shard.py`
- `ml_pipeline/run_external_fetch_staged.sh`
- `ml_pipeline/STAGED_FETCH_ARCHIVE.md`

Core design:

- fetch workers obtain pages;
- validated records enter bounded in-memory queues;
- compression is separated from network fetching;
- dedicated sequential writers append large framed records to shards;
- record headers contain identity/length/checksum information;
- index/checkpoint commits are atomic;
- duplicate/conflicting identities are rejected or surfaced;
- clean stop drains queues and records a verified tail;
- restart trusts a clean index and verifies the tail rather than rescanning everything;
- crash recovery can scan/truncate only a torn tail;
- per-shard locks prevent duplicate writers;
- stale locks are diagnosed rather than blindly ignored;
- archive commit manifests are written only after external hashes verify;
- internal source deletion is allowed only after both model artifact verification and external raw verification.

Fault-injection concerns explicitly considered:

- interruption during fetching;
- interruption during compression;
- interruption during shard append;
- torn record tail;
- interruption while writing checkpoint/index;
- duplicate page replay;
- same identity with conflicting payload;
- stale PID/lock;
- archive copy interrupted before manifest;
- source deletion attempted before verification.

The intended control test was: run the same bounded workload once uninterrupted and once with deliberate failures; resume the failed version; compare ordered identities and payload hashes. The final archives should match exactly except for harmless physical framing/order differences explicitly permitted by the format. This is the meaning of comparing resumed output to an uninterrupted control.

---

## 11. Failed “speedup” launch and recovery to the proven process

### 11.1 The failed v3 21-day launch

`ml_pipeline/run_external_fetch_batch_v3.sh` attempted a large 21-day fetch with:

- 7 concurrent days;
- 24 workers per day;
- sharded spool;
- but the spool was placed directly on external NTFS.

Manifest:

`data/ml_universe/jobs/external_fetch_v3_2026-08-13_21d_causal_enrichment_v4_information/job.json`

Final state:

- `status: interrupted`;
- `failed_days: 7`.

It launched around 11:27 and was interrupted around 11:40 because throughput was catastrophically below the promised improvement. The conceptual large-file architecture was reasonable, but placing the active sharded spool on NTFS and combining aggressive concurrency with unproven orchestration defeated the goal.

### 11.2 Reverting to the proven 10-day fetcher

The project reverted to the older proven fetch process for August 4–13 rather than gambling on marginal speedups. The original job manifest is:

`data/ml_universe/jobs/external_fetch_2026-08-13_10d_causal_enrichment_v4_information/job.json`

It ended with:

- `status: interrupted_for_staged_handoff`;
- 10 days;
- 16 workers/day.

It was stopped only after preparation for the staged handoff, around 17:18, with 20,107 windows snapshotted. Existing work was preserved.

### 11.3 Completed staged handoff

The staged handoff then used internal APFS scratch, high concurrency, HSP3 shards, and legacy completion snapshots:

`data/ml_universe/jobs/external_fetch_staged_handoff_2026-08-13_10d_causal_enrichment_v4_information/job.json`

Final state:

- `status: complete`;
- 10 days;
- 2 concurrent days;
- 48 workers/day;
- 0 failed days;
- external archive root `/Volumes/Seagate Backup Plus Drive/ML`.

This distinction matters: the old job was interrupted, but the staged handoff completed the intended August 4–13 work successfully.

### 11.4 Remaining 11-day launcher

`ml_pipeline/launch_remaining_11d_staged.sh` was prepared for an earlier block, approximately July 24–August 3. It was deliberately prevented from automatically launching while the active batch/storage issue was unresolved. It should be treated as **prepared, not assumed completed**. Verify manifests before using it.

---

## 12. Why reading the old archive became slower than fetching it

The user reasonably objected that it seemed absurd for local reads to take longer than fetching from Helius. The explanation is workload shape:

- network fetching produced many independent compressed page files over hours;
- later materialization needed to discover, open, stat, decompress, and close huge numbers of tiny files;
- NTFS metadata operations on macOS/Paragon were the dominant cost;
- sequential disk bandwidth benchmarks did not reflect this random metadata-heavy workload;
- multiple readers could increase head seeking/metadata contention rather than help.

So “read bandwidth” was not the bottleneck; per-file overhead was. Re-fetching into a sequential large-shard format could genuinely be faster than consolidating the legacy tiny-file corpus.

The user set a hard objective: **20 days of data trained within 24 hours**, with reusable large shards for future retraining. That led to the internal-APFS refetch path.

---

## 13. The August 5–23 internal refetch and rolling materialization/archive pipeline

### 13.1 Legacy refetch chain

`ml_pipeline/run_legacy_refetch_chain.sh` refetched August 5–23 into large HSP3 shards on the internal APFS SSD, using:

- 2 days concurrently;
- 40 fetch workers/day;
- 4 compression workers;
- immutable legacy completion snapshots for exact reconciliation;
- resumable HSP3 shards;
- no deletion of old external tiny files.

Job result:

`data/ml_model/jobs/legacy_refetch_aug05_aug23/result.json`

The original supervisor result says:

- `status: partial`;
- `failed_days: 1`.

That bookkeeping reflects the original August 14 failure. August 14 was subsequently repaired, and the daily status records identify it as `complete_repaired`. Do not mistake the stale aggregate `partial` result for missing final data.

### 13.2 Rolling model/archive chain

`ml_pipeline/run_rolling_model_archive.sh` processed completed days through stages:

1. bundle backfill;
2. causal reference preparation;
3. model feature/target materialization;
4. raw archive copy to external drive;
5. hash/manifest verification;
6. safe internal raw reclamation.

Result:

`data/ml_model/jobs/rolling_model_archive_aug05_aug23/result.json`

Final state: `status: finished`.

Several dates needed targeted repair rather than restarting the whole chain:

- August 14 and 15 had materialization failures;
- August 17 and 18 had reference-stage failures;
- repair scripts/queues resumed only the affected stages;
- final daily status became `complete_repaired` where applicable.

The monitoring policy explicitly prohibited deleting internal raw until both model artifact verification and external raw hash verification succeeded.

### 13.3 Raw archive locations

Important external roots include:

- `/Volumes/Seagate Backup Plus Drive/ML/raw_spool`
- `/Volumes/Seagate Backup Plus Drive/ML/raw_day_shards/causal_enrichment_v4_information/YYYY-MM-DD`
- `/Volumes/Seagate Backup Plus Drive/ML/legacy_refetch_cache/causal_enrichment_v4_information/YYYY-MM-DD`

August 4–13 staged outputs live under the `raw_day_shards` hierarchy. August 14–23 refetched raw data is under `legacy_refetch_cache`. Some older legacy tiny-file prefixes remain. **They were not deleted.**

### 13.4 Model-ready daily artifacts

Each internal day is stored under:

`data/ml_model/daily/YYYY-MM-DD/`

The primary artifact is:

`trajectory_v3_usd.npz`

with a corresponding manifest. These are compact model-ready arrays, not raw transaction archives and not a trained model.

Approximate internal sizes at the end of this work:

- `data/ml_model/daily`: about 2.3 GB;
- `data/ml_model/review/pre_walk_forward_v1`: about 3.2 GB;
- internal free space was roughly 96–97 GiB after the user deleted more than 10 GB of applications.

Recheck before any new large materialization.

---

## 14. SQLite versus raw archive versus model-ready data

A major communication mistake was implying that fetched exact transactions had already been fully imported into `exact_transactions`/`exact_swaps` SQLite tables. They had not.

The project actually had three different data layers:

1. **Universe/control SQLite**
   - graduates, campaigns, planning metadata, status, and selected normalized records;
   - main DB: `data/ml_universe/universe.sqlite`.

2. **Raw exact archive**
   - Helius page responses and exact transaction payloads in compressed page files or HSP3 shards;
   - designed for audit/reconstruction;
   - too large and expensive to duplicate blindly into SQLite.

3. **Model-ready daily arrays**
   - compact 5-second state rows and future targets;
   - stored as NPZ artifacts;
   - used for training/evaluation.

The chosen architecture is:

`external raw archive -> stream decode once -> compact per-day model artifacts/audits -> retain raw externally`

This avoids importing every transaction into a giant database only to scan it again for training. It also allows future feature revisions from retained raw data.

---

## 15. Historical USD market cap and SOL/USD reference

The user initially believed every swap already carried a USD token price. In many PumpSwap records the direct quote is SOL, not USD. For a fixed supply token:

`market_cap_usd = token_price_in_SOL * causal_SOL_USD * token_supply`

The reference must be causal—no future daily close. The implementation/documentation uses completed Coinbase SOL/USD candles; the user explicitly requested keeping this simple rather than overengineering minute-perfect macro data. A single causal daily reference was considered acceptable if consistently applied and documented.

Important decisions:

- model market cap in **USD**, not SOL;
- do not include both absolute token USD price and USD market cap when supply is fixed at 1B, because they are the same information up to a constant scale;
- selected feature is `log_market_cap_usd`;
- `log_market_cap_usd = ln(market_cap_usd)`;
- to convert back, use `exp(log_market_cap_usd)`, not squaring it;
- for example, `exp(12.51)` is approximately $271k.

Related files:

- `ml_pipeline/fetch_sol_usd_candles.py`
- `ml_pipeline/reference_market.py`
- `ml_pipeline/test_reference_market.py`

---

## 16. Liquidity: what is and is not represented

Exact pool liquidity was intentionally excluded from v1 because it was not reconstructed reliably for all historical rows.

The user correctly noted that liquidity leaves behavioral footprints:

- price movement per unit buy/sell flow;
- slippage-like response;
- turnover relative to price movement;
- absorption or fragility;
- volatility and range for a given transaction intensity.

These allow a model to infer some effective depth. However, they are not the same as an exact reserve/liquidity field.

For canonical Pump.fun migrations, initial liquidity is generally seeded and locked, and pool reserves co-move with price. Later deposits/withdrawals are technically possible but believed rare for these new pairs. Therefore liquidity may be highly correlated with market cap, but should not be fabricated as an exact deterministic field unless the pool invariant and reserve history are reconstructed.

Fields such as:

- `net_flow_over_liquidity_*`
- `turnover_over_liquidity_*`

were null because exact liquidity was unavailable. They are excluded from v1 rather than imputed dishonestly.

---

## 17. Bundle / launch-linked concentrated supply

The user's actual concern is not semantic proof of coordination. It is concentration risk: a small set of wallets acquiring a large fraction of supply at launch can later wreck the chart.

The working interpretation became:

- locate creation/migration;
- inspect buys in the same slot and a small number of immediately following slots;
- aggregate launch-linked acquired supply and wallet count;
- treat it as launch-linked concentration even if some participants are ordinary bots/buyers;
- preserve method/window metadata so the definition is reproducible.

The “256 transactions” value was only a safety ceiling for finding the creation transaction. It was never meant to define the first 256 transactions as bundled.

Historical decisions:

- keep `initial_bundled_supply_pct` (conceptually launch-linked concentrated supply);
- keep initial wallet/count information;
- exclude `initial_largest_cluster_pct` because it was falsely named—no genuine wallet graph clustering had been performed;
- exclude `bundle_fingerprint_confidence` from v1 because it was constant among finite rows and provided no learning signal.

Dynamic remaining bundle state was not historically available with sufficient completeness. Correctly reconstructing it requires tracking the launch-linked wallets' later transfers/sales across complete wallet histories. Therefore fields such as remaining supply, retention, unattributed outflow, and seconds since bundle event are excluded from historical v1.

A future model can use dynamic live bundle fields, but training/serving mismatch must be handled deliberately. LightGBM can technically learn from mixed missing/present values, but it may merely learn “historical versus live era.” Better options are:

- accumulate enough live labeled data;
- include explicit availability flags;
- evaluate a base model that never needs dynamic bundle fields;
- optionally add a second live-era model or enrichment head.

Relevant files:

- `ml_pipeline/backfill_bundle_fingerprints.py`
- `ml_pipeline/backfill_bundle_state.py`
- `ml_pipeline/bundle_state.py`
- `ml_pipeline/bundle_state_store.py`

---

## 18. LaserStream live collector

The project recognized that historical lookback is expensive and may represent stale regimes. The best predictor of tomorrow's launch environment may be today's launches, so a raw-first live pipeline was designed.

Implementation lives under:

`ml_pipeline/live_stream_collector/`

Operational scripts:

- `ml_pipeline/build_live_stream_collector.sh`
- `ml_pipeline/run_live_stream_collector.sh`
- `ml_pipeline/status_live_stream_collector.sh`
- `ml_pipeline/stop_live_stream_collector.sh`
- `ml_pipeline/normalize_live_stream.py`

Database:

`data/ml_universe/live_stream.sqlite`

### 18.1 Design goals

- use Helius LaserStream/gRPC for low-latency transactions;
- rely on Helius's replay/lookback semantics and durable slot checkpoint;
- persist raw first before deep normalization;
- signature-keyed idempotence;
- schema compatibility with historical exact transactions;
- quarantine transport-only metadata rather than contaminating model fields;
- support a transaction matching multiple pools;
- allow the normalizer to lag and replay from durable raw records;
- stop/restart safely without duplicate semantic rows.

Tables include historical-compatible normalized transaction data plus:

- `live_transaction_provenance` for transport/replay metadata;
- `live_transaction_pool_matches` for many-to-many pool matching.

Raw payloads are stored as compressed JSON. The durable checkpoint is advanced only after persistence.

### 18.2 Last observed stopped state

The collector and normalizer were stopped. A prior status snapshot reported approximately:

- graduates: 33,219;
- raw transactions: 17,553;
- pool matches: 18,087;
- decoded swaps: 1,600;
- decode backlog: 18,087;
- last block time: 1,787,804,532;
- last durable slot: 442,023,171.

These numbers are stale snapshots and must be rechecked before reporting current state.

The decoder version was later bumped to `pool_balance_delta_v2_native_sol_normalized`. Therefore the apparent decode backlog partly reflects rows needing v2 normalization after the native-SOL fix. Do not assume the collector is broken solely from the backlog count.

### 18.3 Streaming cost/control proposal

The smart live approach is not to stream every Solana transaction forever. It is:

- subscribe narrowly to Pump.fun migration/PumpSwap-relevant programs/accounts;
- detect newly graduated pools;
- follow each relevant pool through a defined observation policy;
- persist exact raw matching transactions;
- reduce or stop deep attention when a coin becomes inactive, while allowing resurgence detection;
- retain replay checkpoints so a short outage can use LaserStream lookback;
- monitor message/credit usage empirically before scaling.

No permanently running production launch was authorized in the final state. Quick small connection tests were allowed.

---

## 19. What one model row represents

One row is **not one transaction**. It is a causal state snapshot for one mint/campaign at a 5-second epoch.

Conceptually, a row at time `t` says:

> Given everything observable for this coin and relevant context up to time `t`, what does its recent state look like, and what outcomes occur over the next 30 seconds, 1 minute, 2 minutes, and 5 minutes?

Transactions within trailing windows are aggregated into features. Future prices after `t` form labels. Features must never use events after `t`.

This structure supports a live execution system that repeatedly recalculates the state and asks the model again rather than making a single launch-time prediction.

---

## 20. Final v1 feature contract

The review dataset selects **105 features**. The families are more important than memorizing every column:

### 20.1 Price and valuation

- `log_market_cap_usd`;
- causal returns over multiple short windows;
- distance from recent high/low;
- drawdown and rebound state;
- range and realized variability;
- path efficiency and directional consistency.

Absolute USD token price is omitted because fixed 1B supply makes it redundant with USD market cap.

### 20.2 Flow

- buy quote volume over short/medium windows;
- sell quote volume;
- net flow;
- buy/sell share;
- acceleration/deceleration of flow;
- transaction counts and rate;
- trade-size statistics.

### 20.3 Breadth and participant behavior

- unique buyers;
- unique sellers;
- buyer novelty/repeat behavior;
- wallet concentration summaries;
- participation breadth versus a few dominant wallets.

### 20.4 Price response and microstructure

- return conditional on flow;
- volatility/range;
- high/low displacement;
- local momentum and reversal state;
- price efficiency/choppiness.

### 20.5 Candlestick/Heikin-Ashi state

- raw 1-minute and 5-minute candle state;
- completed and partial candle information, strictly causal;
- Heikin-Ashi direction/momentum/body/wick-style features at 1m and 5m.

### 20.6 Launch context

- age since graduation/campaign start;
- initial launch-linked bundled/concentrated supply percentage;
- launch-linked wallet count where available.

### 20.7 Time of day

- `hour_sin`;
- `hour_cos`.

These encode UTC hour cyclically so 23:59 and 00:00 are adjacent rather than numerically far apart. The user believes behavior can vary materially by time of day. They are retained experimentally, but must earn their place through ablation and stable walk-forward improvement; 20 days is short enough that accidental hour patterns are a serious overfitting risk.

### 20.8 Explicitly excluded from v1

- exact liquidity-derived fields, because liquidity was not reconstructed reliably;
- all historical dynamic-bundle fields;
- falsely named `initial_largest_cluster_pct`;
- constant bundle confidence;
- aggregate graduate market breadth/cross-section fields that were mostly null or conceptually weak;
- SOL and BTC returns/volatility;
- graduation-count regime fields;
- fabricated or imputed values that would hide missing provenance.

The user explicitly rejected the SOL/BTC macro section and broad graduate-market aggregate section as unnecessary/bullshit for v1. Do not silently reintroduce them.

---

## 21. Market regime and recency weighting

The user proposed modestly increasing the weight of recent training data each day while decreasing the oldest data. The motivation is valid: volume, upside opportunity, rug frequency, and participant behavior change.

But regime effects may be asymmetric:

- rug frequency may remain stable while runner magnitude increases;
- runner probability may rise while downside also worsens;
- rugs may decrease while runners improve;
- both tails may become more extreme;
- only calibration may change while ranking relationships remain stable.

Therefore do not apply one global decay factor and assume the problem is solved. Evaluate recency separately for:

- return-distribution head;
- upside-runner head;
- downside-risk head;
- initial launches;
- resurgences;
- different market-cap/age bands.

Candidate validation designs:

- expanding-window training;
- rolling-window training;
- exponential recency weights;
- explicit regime features derived only from causal aggregate activity;
- a separate regime classifier/state model;
- calibration refresh without full model retraining.

The first walk-forward should compare at least an unweighted baseline with one modest, predeclared recency schedule rather than tuning many decay constants on the final holdout.

---

## 22. Targets: what the model predicts and does not predict

The selected first model has three kinds of output at four horizons: 30, 60, 120, and 300 seconds.

### 22.1 Return distribution

For each horizon, predict a probability distribution across **nine return bins** spanning negative and positive outcomes. This is preferable to only asking “up before down” because the user wants the full range of potential returns and associated probabilities.

It does not promise an exact return. It estimates a conditional distribution given the current state.

### 22.2 Runner probability

For each horizon:

`P(maximum favorable excursion >= +50%)`

This asks whether price reaches at least +50% at any point within the horizon, not whether terminal return ends at +50%.

### 22.3 Downside probability

For each horizon:

`P(maximum adverse excursion <= -20%)`

This asks whether price hits at least a 20% drawdown within the horizon.

Together this yields 12 model heads:

- 4 return-distribution heads;
- 4 runner heads;
- 4 downside heads.

### 22.4 What is not predicted yet

- exact executable PnL after fees/slippage;
- optimal position size;
- buy/hold/sell action;
- causal effect of buying;
- rug identity with certainty;
- long-horizon price destiny;
- best order route or priority fee;
- an RL value function.

The prediction model informs execution; it is not the execution policy.

---

## 23. How an execution system should use the predictions

At each state update, an execution layer can query the model and compare expected upside, downside, path risk, costs, and current position.

Conceptual policy inputs:

- full return-bin probabilities;
- probability of +50% MFE by each horizon;
- probability of -20% MAE by each horizon;
- probability calibration/uncertainty;
- current market cap/liquidity proxy;
- estimated slippage, fees, and latency;
- whether already flat/long;
- recent change in predictions, not only their level.

Examples:

- **Buy:** upside distribution and runner probability improve enough that expected utility after costs exceeds the downside/rug risk by a margin.
- **Continue holding:** favorable probabilities remain strong and have not deteriorated enough to justify paying exit/re-entry costs.
- **Reduce/sell:** downside probability rises, upside collapses, expected value turns negative, or a risk limit is hit.
- **Do nothing:** edge is too small relative to calibration error and execution cost.

Thresholds must be learned or simulated on strictly out-of-sample predictions. Do not declare “buy whenever P(+50%) > X” based on the same data used to tune X.

The dynamic quality comes from recomputing probabilities as the state changes. Nonlinear LightGBM interactions allow similar but not identical feature combinations to map to similar risks; this avoids rigid handcrafted rules.

RL may later manage execution/position decisions, but it should not replace the first supervised forecasting model. First establish that the forecasts are calibrated and useful.

---

## 24. Model families considered

### 24.1 Logistic regression

Mandatory transparent sanity baseline. Benefits:

- proves whether simple approximately linear relationships contain information;
- exposes leakage or broken labels when results are impossibly strong;
- easy to debug and calibrate;
- provides a hurdle the complex model must beat.

Using a baseline is not naive caution; it prevents spending weeks on complexity that performs no better than a simple reference.

### 24.2 LightGBM

Chosen first serious model because:

- tabular heterogeneous features;
- nonlinear interactions;
- missing-value support;
- fast training and near-constant-time inference per query for a fixed model;
- good fit for short-horizon microstructure/alpha-style signals;
- inspectable feature importance and tree behavior;
- much cheaper and easier to audit than deep sequence models.

### 24.3 Later challengers

- survival/competing-risk models for which barrier occurs first and when;
- Hawkes processes for event intensity/bursting;
- HMM/state-space models for latent regimes;
- CNN/LSTM/TCN for raw transaction sequences;
- transformers only if longer sequence structure justifies cost;
- bagging/ensembles after individual models prove complementary;
- reinforcement learning for execution/position management, not first prediction.

Ensembling is plausible, but doing it before proper validation merely ensembles errors and leakage.

---

## 25. August 24 single-day smoke experiment

Before the 20-day dataset was ready, August 24 was used as a one-day smoke test.

Approximate dataset:

- 210,384 rows;
- 924 mints;
- 138 candidate features before final selection;
- 80 target columns;
- 123,522 training rows;
- 39,070 validation rows;
- 40,744 chronological test rows;
- 7,048 purged rows around split boundaries.

The purge prevents future label windows from crossing a split and leaking outcomes.

Preliminary results showed meaningful separation over constants, particularly for runner/downside ranking. It was encouraging but only a smoke test. Once results were inspected, August 24 was no longer a pristine untouched test for repeated tuning.

### 25.1 Campaign transfer experiment

The user questioned whether training on initial launch campaigns helps later resurgences. That was exactly the right concern. A comparison evaluated:

- launch-only model/evaluation;
- resurgence behavior;
- mixed campaigns.

The mixed approach did not materially harm unseen-launch performance and helped resurgence performance enough that the project returned to a mixed first model. Nevertheless:

- never scatter rows from one campaign randomly across splits;
- report launch and resurgence results separately;
- consider whole-mint holdouts to measure truly unseen coins;
- if earlier campaigns from the same mint are permitted, ensure only genuinely prior history is available.

---

## 26. The native-SOL decoding defect

This was the most important data-quality defect found before training.

### 26.1 Symptom

August 21 showed an `unsupported_rate` around **13.2204%**, far above other days near 0.03–0.12%. Many records were marked `missing_quote_pool_leg`.

### 26.2 Root cause

Some PumpSwap pools represent native SOL using the system/native sentinel:

`11111111111111111111111111111111`

But actual token balance legs use wrapped SOL:

`So11111111111111111111111111111111111111112`

The decoder searched for the sentinel as the quote token in balance arrays and failed to match the WSOL balance leg. Real swaps were therefore classified as missing a quote-pool leg.

### 26.3 Diagnosis

- sampled 1,800 transactions across six affected windows;
- confirmed they were real PumpSwap swaps, not random irrelevant transactions;
- August 21 had about 460,851 affected rows out of 461,732 missing cases, leaving only roughly 881 background unsupported cases before exact repair;
- the issue affected 17 of 20 dates;
- August 5, 7, and 11 were unaffected.

### 26.4 Fix

- normalize the native SOL sentinel to WSOL for balance-leg matching;
- bump decoder version to `pool_balance_delta_v2_native_sol_normalized`;
- patch historical decoder and live normalizer consistently;
- selectively repair only affected mints/dates;
- recompute whole affected mint trajectories because adding missed swaps changes downstream rolling features and future targets—not only the flagged rows;
- stage repaired artifact;
- validate schema, shapes, row identities, and invariants;
- preserve unaffected rows byte-identically;
- hash and back up the prior artifact;
- atomically install repaired artifact.

Backups:

`data/ml_model/daily/native_sol_repair_backup/YYYY-MM-DD`

Recovered swaps by day:

| Date | Rows | Mints | Final unsupported rate | Recovered native-SOL swaps |
|---|---:|---:|---:|---:|
| Aug 04 | 421,593 | 1,004 | 0.0229% | 123,578 |
| Aug 05 | 410,571 | 989 | 0.0280% | 0 |
| Aug 06 | 382,439 | 884 | 0.0286% | 138 |
| Aug 07 | 340,307 | 999 | 0.0280% | 0 |
| Aug 08 | 711,785 | 997 | 0.0248% | 12,231 |
| Aug 09 | 667,931 | 1,151 | 0.1098% | 31,868 |
| Aug 10 | 348,351 | 1,050 | 0.0343% | 9,245 |
| Aug 11 | 663,621 | 1,065 | 0.0298% | 0 |
| Aug 12 | 560,202 | 1,121 | 0.0334% | 2,107 |
| Aug 13 | 518,705 | 1,061 | 0.1231% | 1,640 |
| Aug 14 | 401,232 | 1,123 | 0.0607% | 235,324 |
| Aug 15 | 325,006 | 954 | 0.0338% | 226,835 |
| Aug 16 | 231,640 | 965 | 0.0333% | 52,705 |
| Aug 17 | 495,780 | 1,098 | 0.0302% | 38,476 |
| Aug 18 | 513,848 | 1,160 | 0.0283% | 59,338 |
| Aug 19 | 437,215 | 1,123 | 0.0454% | 31,434 |
| Aug 20 | 365,092 | 1,106 | 0.0299% | 24,755 |
| Aug 21 | 345,387 | 1,135 | 0.0279% | 460,768 |
| Aug 22 | 243,184 | 1,073 | 0.0332% | 52,472 |
| Aug 23 | 274,442 | 998 | 0.0344% | 34,244 |

Total recovered: **1,397,158** swaps. Duplicate campaign membership after repair: zero.

Relevant files:

- `ml_pipeline/decode_enrichment_windows.py`
- `ml_pipeline/repair_native_sol_materializations.py`
- `ml_pipeline/test_repair_native_sol_materializations.py`
- `ml_pipeline/normalize_live_stream.py`

---

## 27. Pre-walk-forward review pipeline

The review pipeline is:

`ml_pipeline/run_pre_walk_forward_review.sh`

Stages:

1. wait for daily materializations;
2. prepare indexed dataset without opening the final holdout for feature/label inspection;
3. audit selected training/validation/preliminary-test data;
4. train logistic and LightGBM review benchmarks;
5. write summaries/manifests;
6. stop at `awaiting_user_review`;
7. do **not** start walk-forward automatically.

Current output root:

`data/ml_model/review/pre_walk_forward_v1/`

Important subdirectories:

- `dataset/`
- `benchmarks/`

The final holdout dates were mechanically repaired for the decoder defect, but their feature/label distributions were not opened for tuning. Mechanical correctness repair is not the same as outcome inspection.

---

## 28. Logistic regression numeric failure and hardening

After native-SOL repair, the first benchmark run failed during logistic calibration.

### 28.1 Symptom

- SGD with `learning_rate='optimal'` produced coefficient overflow;
- some standardized feature values reached about `|z| = 1,587`;
- campaign weights reached about 56.8;
- predicted probabilities collapsed/non-finite;
- temperature calibration failed with NaNs.

This was a numerical robustness problem, not evidence that the dataset was corrupt.

### 28.2 Fix

Only the logistic baseline path was hardened:

- standardized logistic inputs clipped to ±20;
- fixed learning rate `0.001`;
- guards assert finite coefficients, decision scores, probabilities, and row sums;
- hardening metadata saved with the model;
- extreme-value end-to-end regression test added.

LightGBM and raw data were not clipped or modified by this fix.

### 28.3 Audit reducer defect

A separate audit reducer bug allowed an all-null chunk to poison min/max aggregation with NaN, hiding a constant feature. It was fixed. `bundle_fingerprint_confidence` was identified as constant and removed from the selected feature set.

Failed/stale review artifacts were preserved for diagnosis:

- `data/ml_model/review/archive/pre_walk_forward_v1_before_native_sol_repair_20260828`
- `data/ml_model/review/archive/pre_walk_forward_v1_before_numeric_hardening_20260828`
- corresponding job archives under `data/ml_model/jobs/archive/`.

Relevant final tests passed, including repair and benchmark tests. The last reported focused suite had 15 passing tests. Do not claim the entire repository test suite passed unless rerun.

---

## 29. Current preliminary benchmark results

Training rows:

- August 4–13: **5,025,505** rows.

Validation rows:

- August 14–16: **957,878** rows.

Preliminary chronological test rows:

- August 17–18: **1,009,628** rows.

Untouched holdout:

- August 19–23.

### 29.1 Head-level comparison

| Target | Logistic | LightGBM |
|---|---:|---:|
| 30s return distribution log-loss | 1.104744 | **0.877353** |
| 30s +50% MFE average precision | 0.130606 | **0.389144** |
| 30s -20% MAE average precision | 0.310824 | **0.516602** |
| 60s return distribution log-loss | 1.243681 | **1.022241** |
| 60s +50% MFE average precision | 0.169487 | **0.382748** |
| 60s -20% MAE average precision | 0.412597 | **0.589912** |
| 120s return distribution log-loss | 1.376813 | **1.153889** |
| 120s +50% MFE average precision | 0.211642 | **0.392052** |
| 120s -20% MAE average precision | 0.520056 | **0.670675** |
| 300s return distribution log-loss | 1.547382 | **1.312073** |
| 300s +50% MFE average precision | 0.264543 | **0.415439** |
| 300s -20% MAE average precision | 0.651291 | **0.760920** |

LightGBM won 12 of 12 comparisons.

### 29.2 Natural prevalence and LightGBM binary metrics

| Event | Natural prevalence | Average precision | ROC AUC | Brier |
|---|---:|---:|---:|---:|
| +50% within 30s | 1.6615% | 0.38914 | 0.94689 | 0.01248 |
| +50% within 60s | 2.7737% | 0.38275 | 0.93229 | 0.02096 |
| +50% within 120s | 4.4170% | 0.39205 | 0.91661 | 0.03287 |
| +50% within 300s | 7.3065% | 0.41544 | 0.89501 | 0.05241 |
| -20% within 30s | 5.1345% | 0.51660 | 0.94031 | 0.03343 |
| -20% within 60s | 8.0148% | 0.58991 | 0.93637 | 0.04651 |
| -20% within 120s | 11.8006% | 0.67068 | 0.93258 | 0.05933 |
| -20% within 300s | 18.0161% | 0.76092 | 0.92520 | 0.07524 |

Average precision is **not** “the percentage of recommended trades that win.” It summarizes the precision-recall ranking curve across all thresholds. A practical trading threshold still has to be chosen on out-of-sample predictions and evaluated with costs.

### 29.3 Return-distribution comparison

| Horizon | Constant log-loss | LightGBM log-loss | LightGBM class accuracy |
|---|---:|---:|---:|
| 30s | 1.10657 | **0.87735** | 0.62554 |
| 60s | 1.28545 | **1.02224** | 0.55309 |
| 120s | 1.44862 | **1.15389** | 0.51453 |
| 300s | 1.64320 | **1.31207** | 0.47874 |

Log-loss has no universal “good” cutoff; it is meaningful relative to the class distribution and a baseline. Lower is better because confident wrong predictions are punished heavily. The improvement over the constant model is encouraging.

### 29.4 Correct interpretation

What these results support:

- feature/label pipeline is learning nontrivial temporal structure;
- nonlinear interactions add value over the linear baseline;
- both upside-runner and downside-risk ranking are promising;
- the project is ready for careful walk-forward evaluation.

What they do not support:

- guaranteed live profitability;
- a 39% winner rate;
- exact expected return;
- a finished execution strategy;
- immunity to leakage, regime shift, fees, latency, or slippage;
- deployment.

---

## 30. Why there is a holdout and how walk-forward differs

Once August 17–18 results were viewed, that block became “spent” for development. Repeatedly changing features/hyperparameters after seeing it would overfit the test itself. Therefore August 19–23 remains sealed as a final check after the design is frozen.

The current review trained once on an earlier block, calibrated on a middle block, and tested once on a later block.

Walk-forward validation—also called rolling/forward-chaining cross-validation—repeats the real temporal process:

1. train only on past dates;
2. validate/calibrate on a subsequent period;
3. predict the next unseen day/block;
4. move forward;
5. optionally expand or roll the training window;
6. aggregate strictly out-of-sample predictions across folds.

Rows whose future labels cross a boundary must be purged. Campaign/mint leakage rules must be explicit. Metrics should be reported jointly and separately for:

- initial launches;
- later resurgences;
- unseen mints;
- mints with legitimate earlier history;
- time-of-day cohorts;
- market-cap/age bands;
- prevalence and calibration by fold.

Walk-forward has not started because the user requested a deliberate review gate first.

---

## 31. Earlier versus later data

It is valid to fetch dates earlier than August 4 and prepend them to training. That is not temporal leakage because older observations precede the evaluation period. However:

- older regimes may be less relevant;
- they can dominate row count;
- class prevalence and runner magnitude may differ;
- a model may learn stale behavior;
- recency weighting/window selection must be evaluated, not assumed.

The preferred next data priority is **August 24 onward**, because it is genuinely forward and recent. A frozen current model can score it before those dates are incorporated into retraining. This provides stronger evidence than endlessly adding older history.

The prepared July 24–August 3 staged launcher can still add earlier data later, but verify that it was never run and assess Helius cost/value first.

---

## 32. Monitoring automations and process state

Several five-minute heartbeat automations monitored fetch/materialization work. They were intentionally lightweight:

- check supervisor and expected workers;
- inspect narrow recent log tails;
- compare checkpoint/manifest growth;
- check disk headroom;
- avoid broad `find`, `du`, payload scans, or external archive traversal;
- intervene only on crashes, repeated errors, duplicate jobs, no progress across consecutive checks, mismatched manifests, or dangerous disk pressure.

The `watch-19-day-ml-refetch` automation was deleted after all obligations and review benchmarks completed.

At final handoff there should be no active historical fetch/materialization/training pipeline. Verify with process state before relying on this. The external drive may be ejected when no process uses it.

A broad `lsof +D`-style probe against the external archive hung more than once and had to be killed. Avoid recursive `lsof` on that tree. Use narrow process checks, known PID files, or exact open paths.

---

## 33. Repository/file map

### Core documentation

- `ml_pipeline/README.md` — overall pipeline and commands.
- `ml_pipeline/ENRICHMENT_POLICY.md` — historical window policy evolution and causal rules.
- `ml_pipeline/STAGED_FETCH_ARCHIVE.md` — sharded spool, shutdown/resume, archive commit protocol.
- `ml_pipeline/MODEL_DEVELOPMENT.md` — model contract, experiments, metrics, findings.
- `ml_pipeline/RECENT_WORK.txt` — earlier compact notes; superseded in breadth by this document.

### Historical fetch and storage

- `ml_pipeline/plan_enrichment_windows.py`
- `ml_pipeline/spool_enrichment_pages.py`
- `ml_pipeline/spool_enrichment_sharded.py`
- `ml_pipeline/spool_checkpoint_v2.py`
- `ml_pipeline/sharded_spool_v3.py`
- `ml_pipeline/run_external_fetch_batch.sh`
- `ml_pipeline/run_external_fetch_batch_v3.sh`
- `ml_pipeline/run_external_fetch_staged.sh`
- `ml_pipeline/run_legacy_refetch_chain.sh`
- `ml_pipeline/legacy_completion_snapshot.py`
- `ml_pipeline/archive_day_shard.py`
- `ml_pipeline/archive_legacy_cache.py`
- `ml_pipeline/archive_training_source.py`
- `ml_pipeline/day_archive_reader.py`

### Decode/materialization

- `ml_pipeline/decode_enrichment_windows.py`
- `ml_pipeline/materialize_trajectory_v2.py`
- `ml_pipeline/materialize_archive_trajectory.py`
- `ml_pipeline/build_trajectory_dataset.py`
- `ml_pipeline/trajectory_features_v2.py`
- `ml_pipeline/trajectory_targets_v2.py`
- `ml_pipeline/trajectory_dataset_index.py`
- `ml_pipeline/model_contract.py`
- `ml_pipeline/reference_market.py`
- `ml_pipeline/repair_native_sol_materializations.py`

### Training/review

- `ml_pipeline/prepare_review_dataset.py`
- `ml_pipeline/review_training_policy.py`
- `ml_pipeline/training_policy.py`
- `ml_pipeline/run_pre_walk_forward_review.sh`
- `ml_pipeline/train_review_benchmarks.py`
- `ml_pipeline/train_trajectory_logistic_v2.py`
- `ml_pipeline/train_trajectory_lightgbm_v3.py`
- `ml_pipeline/evaluate_campaign_transfer.py`
- `ml_pipeline/compare_trajectory_models.py`
- `ml_pipeline/inspect_trajectory_prediction.py`

### Live collector

- `ml_pipeline/live_stream_collector/Cargo.toml`
- `ml_pipeline/live_stream_collector/src/main.rs`
- `ml_pipeline/normalize_live_stream.py`
- `ml_pipeline/run_live_stream_collector.sh`
- `ml_pipeline/stop_live_stream_collector.sh`
- `ml_pipeline/status_live_stream_collector.sh`

### Key data/status paths

- `data/ml_universe/universe.sqlite`
- `data/ml_universe/live_stream.sqlite`
- `data/ml_model/daily/YYYY-MM-DD/trajectory_v3_usd.npz`
- `data/ml_model/review/pre_walk_forward_v1/dataset`
- `data/ml_model/review/pre_walk_forward_v1/benchmarks`
- `data/ml_model/jobs/pre_walk_forward_review_v1/status.json`
- `/Volumes/Seagate Backup Plus Drive/ML/`

---

## 34. Git/worktree warning

The repository contains extensive uncommitted work. At the final check, modified tracked files included core pipeline and Rust files, and dozens of pipeline scripts/tests/docs were untracked. `.venv-ml/` was also untracked.

Do not run:

- `git reset --hard`;
- `git checkout -- ...`;
- `git clean`;
- broad deletion of generated-looking paths;
- automatic formatting over the entire repository.

First inspect `git status --short`, separate user-existing work from task changes, and create a deliberate commit plan if the user asks. No claim is made that the current state is committed or clean.

---

## 35. Known open questions and risks

### Data/feature questions

- Does `hour_sin/hour_cos` improve stable walk-forward performance or only memorize 20 days?
- Does initial launch-linked supply improve ranking after controlling for market cap/flow?
- How should dynamic bundle state be introduced once enough live labels exist?
- Should exact reserves/liquidity be reconstructed, or are response-to-flow features sufficient?
- Which features dominate, and are any suspiciously target-like/leaky?
- Are label bins stable across folds and regimes?
- Are repeated 5-second rows overweighting long campaigns despite campaign weights?

### Validation questions

- How does performance vary by day/fold?
- Is calibration stable or only ranking?
- How does the model perform on entirely unseen mints?
- How does it perform on later resurgences with/without earlier mint history?
- Does modest recency weighting help consistently?
- Do results survive realistic fees, slippage, latency, and entry eligibility?
- What precision/coverage exists at the top-scored tail where a bot would actually trade?

### Live questions

- Re-normalize/backfill v2 live decoder backlog before treating live database as model-ready.
- Measure actual LaserStream cost per graduate/pool/day.
- Define when a live coin leaves active monitoring and how resurgence watch remains cheap.
- Verify historical and live feature parity column by column.
- Decide whether live dynamic bundle enrichment feeds a separate model/version.

### Operational questions

- Confirm external drive mount and archive manifests before any reconstruction.
- Confirm no duplicate supervisors/workers before launching.
- Preserve clean-checkpoint fast restart behavior.
- Avoid active small-file work on NTFS.
- Watch internal SSD headroom before refetch/materialization.

---

## 36. Recommended next-agent sequence

The next agent should proceed in this order unless the user changes priorities.

### Step 1: verify—not assume—current state

Read narrowly:

- `data/ml_model/jobs/pre_walk_forward_review_v1/status.json`;
- benchmark summary/manifests under `data/ml_model/review/pre_walk_forward_v1/benchmarks`;
- dataset manifest/index under `data/ml_model/review/pre_walk_forward_v1/dataset`;
- `git status --short`;
- `df -h` for internal and external paths;
- known PID/status files only.

Do not broadly scan the external drive.

### Step 2: present the pre-walk review to the user in plain language

Explain:

- what each target means;
- natural prevalence;
- why average precision is not hit rate;
- LightGBM versus logistic improvement;
- calibration/Brier meaning;
- strongest caveats;
- feature audit and missingness;
- why holdout remains sealed.

### Step 3: agree on the frozen walk-forward contract

Explicitly confirm:

- 105 selected features;
- 12 heads;
- 5-second row cadence;
- campaign weighting;
- launch/resurgence reporting;
- whole-mint/unseen-mint audit;
- purge duration;
- rolling versus expanding folds;
- one predeclared recency-weight comparison;
- hour-of-day ablation;
- no dynamic bundle/liquidity/macro fields in v1;
- no automatic policy threshold tuning on final holdout.

### Step 4: run walk-forward only after user authorization

Persist every fold's:

- exact train/validation/test dates;
- dataset hashes;
- feature contract/version;
- model hyperparameters;
- calibration parameters;
- row/campaign/mint counts;
- prevalence;
- metrics;
- out-of-sample predictions.

### Step 5: execution-policy simulation

Only after trustworthy out-of-sample predictions exist:

- evaluate threshold/utility policies;
- include fees, slippage, latency, and inability to exit at every marked price;
- avoid using MFE as realizable PnL;
- report coverage and trade count, not only conditional win rate;
- compare continuous re-evaluation versus single-entry prediction;
- keep RL out until a supervised forecast and simulator are credible.

### Step 6: forward data and live collection

Prioritize August 24 onward. Freeze a model first, score forward data, then roll it into later training. Resume LaserStream only with explicit monitoring/cost policy and decoder v2 backlog handling.

---

## 37. Non-negotiable interpretive cautions

- MFE says a price level occurred, not that a trader captured it.
- AUC says ranking, not calibration or profitability.
- Average precision is not a literal win rate.
- Low log-loss is relative to prevalence/baseline; there is no universal magic score.
- One chronological test is not walk-forward evidence.
- The final holdout must not become an iterative tuning set.
- A fast refetch is not automatically a correct refetch; reconcile immutable snapshots.
- A completed raw fetch is not a materialized feature day.
- A materialized day is not necessarily included in training.
- A model benchmark is not a trading strategy.
- A high-return rare tail makes accuracy especially misleading.
- Strong early metrics can still arise from leakage, duplicate campaign membership, mint overlap, timestamp errors, or target construction bugs.
- Never state a Helius credit forecast without verified billing logic.
- Never promise a hardware/network speedup without identifying the actual bottleneck.

---

## 38. Compact glossary for a fresh thread

- **Graduate:** Pump.fun token migrated/graduated into its post-bonding-curve pool.
- **Campaign:** contiguous activity episode for a mint; initial launch or later resurgence.
- **Window:** selected historical interval to fetch under the causal enrichment policy.
- **Page:** one Helius paginated response, typically up to about 100 full transactions.
- **Raw spool/archive:** compressed exact response data retained for reconstruction/audit.
- **HSP3:** project large append-only framed shard format with checksums/indexes.
- **Materialization:** decode raw transactions into 5-second feature/target rows.
- **Model-ready artifact:** daily NPZ arrays plus manifest; not a trained model.
- **MFE:** maximum favorable excursion within a future horizon.
- **MAE:** maximum adverse excursion within a future horizon.
- **Calibration:** whether predicted probabilities match observed frequencies.
- **Holdout:** untouched later data reserved for a final unbiased check.
- **Walk-forward:** repeatedly train on past and evaluate on the next future block.
- **Purge:** remove boundary rows whose future label horizon crosses into another split.
- **Causal:** available at or before prediction time; no future information.
- **Launch-linked concentration:** supply acquired in same/near-launch slots, used as concentration risk regardless of coordination semantics.

---

## 39. Final truth table

| Item | State at handoff |
|---|---|
| August 4–23 model-ready days | Materialized and repaired |
| August 4–13 staged historical fetch | Complete, 0 failed days |
| Failed v3 21-day speedup run | Interrupted, abandoned |
| August 5–23 internal refetch supervisor result | Says partial due original Aug14 failure; final day later repaired |
| Rolling model/archive pipeline | Finished |
| Native-SOL repair | Complete across affected dates |
| Pre-walk audit/benchmarks | Complete |
| Logistic baseline | Trained and numerically hardened |
| LightGBM preliminary benchmark | Trained; won 12/12 heads |
| August 19–23 holdout | Sealed from feature/label tuning |
| Walk-forward evaluation | Not started |
| Execution model/bot integration | Not built from these forecasts yet |
| LaserStream collector code | Implemented and tested in small runs |
| LaserStream production ingestion | Stopped/not continuously running |
| Live v2 decoder backlog | Exists/needs deliberate normalization handling |
| Old tiny external archives | Preserved, not deleted |
| External drive needed for immediate walk-forward | No, if internal artifacts remain valid |
| External drive needed for raw reconstruction/future historical work | Yes |
| July 24–August 3 additional historical batch | Launcher prepared; do not assume run |
| Repository clean/committed | No; extensive uncommitted work |

---

## 40. Closing instruction to the next agent

This project now has enough machinery that the primary risk is no longer “can we train a model?” The primary risks are subtle data semantics, causal leakage, operational ambiguity, and overinterpreting preliminary metrics.

Do not restart the project from scratch. Do not discard the raw-first architecture. Do not reopen already solved bottlenecks without evidence. Use the current manifests and artifacts, explain every stage precisely, and keep the user involved at the review gates.

The next concrete milestone is a reviewed, frozen walk-forward specification followed by reproducible fold-by-fold evaluation. The goal is not merely a higher score; it is a probability model whose outputs remain calibrated enough under forward regime change that a separate execution layer can repeatedly make buy/hold/sell decisions after realistic costs.
