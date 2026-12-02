# Acquisition and dataset tooling

This directory contains the transaction discovery, backfill, archive and
materialization tools, including the live stream collector. Start with the
[Emerald acquisition plan](../../acquisition_sprint_20260907/continuous_first12h/README.md)
for the corpus workflow. The earlier trajectory training and evaluation code
lives in [past experiments](../../past_experiments/forecasting/). Its original
command paths are preserved below for reference.

## Historical pipeline notes

> **Direction boundary (2026-09-02):** raw collection, causal decoding,
> normalization, storage, and integrity tooling in this directory may be reused.
> The former supervised LightGBM/logistic targets and fixed-horizon training path
> are historical only and must not be treated as the current agent. Current
> specification: [`../RL_COIN_TRADING_DOSSIER_2026-09-02.md`](../../docs/RL_COIN_TRADING_DOSSIER_2026-09-02.md).

## Trajectory-v3 USD model smoke comparison

The current research artifact normalizes token price and quote flow to USD causally,
exposes USD market cap without duplicating absolute token price, and compares the mandatory
logistic baseline with a fixed LightGBM challenger on an identical chronological split:

```bash
PYTHONPATH=ml_pipeline .venv-ml/bin/python ml_pipeline/materialize_trajectory_v2.py --replace --workers 6
PYTHONPATH=ml_pipeline .venv-ml/bin/python ml_pipeline/train_trajectory_logistic_v2.py --replace
PYTHONPATH=ml_pipeline .venv-ml/bin/python ml_pipeline/train_trajectory_lightgbm_v3.py --replace
PYTHONPATH=ml_pipeline .venv-ml/bin/python ml_pipeline/compare_trajectory_models.py
```

This is a one-day model-family smoke comparison, not evidence of deployable trading edge.

## Live graduated-coin stream

`live_stream_collector/` is an isolated Helius LaserStream ingestion crate. It
subscribes globally to Pump migration and PumpSwap transaction traffic, imports
the historical graduated-pool registry, and writes live records into the same
canonical `exact_transactions` schema used by historical enrichment.

Transport-only facts (`observed_at_ms`, commitment, replay state and filter
labels) live in `live_transaction_provenance`; they are excluded from model
inputs. This prevents the model from learning accidental differences between
historical RPC collection and current gRPC collection. Window selection remains
downstream: ingestion does not discard transactions based on today's policy.

```bash
# Compile plus a zero-network schema/config check.
ml_pipeline/build_live_stream_collector.sh run -- --check
ml_pipeline/test_live_stream_collector.sh

# Continuous collection (HELIUS_API_KEY; EWR endpoint by default).
ml_pipeline/run_live_stream_collector.sh
ml_pipeline/status_live_stream_collector.sh
```

The live database defaults to `data/ml_universe/live_stream.sqlite`, separate
from the actively backfilled historical database to avoid writer contention.
Canonical records merge later through signature-keyed idempotent inserts.

## End-to-end approach

The objective is a causal, rolling model of post-graduation price trajectory.
At every observation time, the model may use the history available at that
instant and must estimate what is likely to happen next. It is not a one-time
"good coin / bad coin" classifier, and it does not assume that a handcrafted
entry or exit branch remains stable as the strategy changes.

### 1. Define the historical universe

- Include every Pump.fun coin that completed migration from the bonding curve.
- Do not select coins by eventual market cap, profitability, survival, or
  whether Jupiter surfaced them.
- Retain rugs, low-ceiling launches, quiet failures, ordinary launches,
  runners, and later reactivation campaigns. These are all necessary examples.
- Store this work separately from live Strategy 4/5 and replay databases.

### 2. Build a cheap lifetime activity map

- Page through each migrated pool's signatures once.
- Store five-minute transaction counts and slot bounds, not full parsed
  transactions.
- Skip calendar-time dead zones naturally: no transaction means no stored
  activity bucket.
- Checkpoint every pool so interrupted or deferred work resumes from the exact
  cursor and historical upper boundary.

This coarse pass finds when activity existed without spending parsed-transaction
credits on every dead coin and every inactive hour.

### 3. Cluster activity into campaigns

- Split on hard inactivity gaps.
- Also split when a quiet valley is followed by material reacceleration.
- Preserve the algorithm version so campaign definitions can be regenerated and
  compared without corrupting older results.
- Treat the initial post-migration move and later resurgences as separate
  campaigns of the same coin.

### 4. Validate collection and campaign boundaries

Run local, read-only validation before expensive enrichment:

- Every requested day exists and reports completed migration/activity phases.
- Every graduate has one pool and the expected scan state.
- No duplicate pool ownership, orphaned records, pool mismatches, invalid scan
  bounds, or buckets outside the scan range.
- Campaign ordinals and time ranges are valid and non-overlapping.
- Stored campaign counts reconcile with their underlying activity buckets.
- Long, sparse, extremely active, and unusually close campaign boundaries are
  reported as bounded inspection samples.

The validator does not call Helius and does not mutate the database:

```bash
python3 ml_pipeline/validate_campaigns.py \
  --start-date 2026-08-22 \
  --days 10 \
  --output data/ml_universe/validation_aug13_aug22.json
```

Only explicitly selected follow-up investigations should spend RPC credits.

### 5. Decode exact campaign transactions

- Decode every campaign under one consistent policy; do not enrich only known
  winners or visually interesting coins.
- Begin five minutes before the coarse campaign start. This pre-roll captures
  the final quiet bucket and the true onset of acceleration despite the coarse
  five-minute boundary.
- Stop after the campaign's activity terminates, with a small bounded post-roll
  if required for outcome measurement.
- Jump over the dead gap to the next campaign rather than decoding empty time.
- Store raw decoded swaps compactly so features can be regenerated without
  paying Helius again.

Implementation is deliberately split into planning and execution:

```bash
# Zero-credit preview. Reads the coarse five-minute activity map only.
python3 ml_pipeline/plan_enrichment_windows.py \
  --start-date 2026-08-24 --days 1 --workers 8

# Persist the versioned plan, still with zero network/RPC usage.
python3 ml_pipeline/plan_enrichment_windows.py \
  --start-date 2026-08-24 --days 1 --workers 8 --write-plan

# Zero-credit fetch preview for the stored plan.
python3 ml_pipeline/decode_enrichment_windows.py \
  --policy-version causal_enrichment_v1

# Actual fetching requires both --execute and an explicit hard credit bound.
python3 ml_pipeline/decode_enrichment_windows.py \
  --policy-version causal_enrichment_v1 \
  --workers 4 --max-rpc-credits 10000 --execute
```

The policy history is recorded in `ml_pipeline/ENRICHMENT_POLICY.md`. The paid
pilot now uses v4: causal launch, expansion, contraction, resurgence and stable
control episodes are complete and uncapped, while redundant baseline grinding
is omitted.

```bash
python3 ml_pipeline/plan_enrichment_windows.py \
  --start-date 2026-08-24 --days 32 --workers 8 \
  --policy-version causal_enrichment_v4_information \
  --write-plan --replace-policy
```

Run the August 24 one-day paid decoder pilot only after checking the dry-run
credit estimate:

```bash
python3 ml_pipeline/decode_enrichment_windows.py \
  --policy-version causal_enrichment_v4_information \
  --start-date 2026-08-24 --days 1 --workers 16

ml_pipeline/run_decoder_pilot.sh
```

The pilot wrapper defaults to 96 concurrent window workers and a fail-closed
20M-credit ceiling. Running it without confirmation only creates and previews
the local plan, spending zero RPC credits. Launch the paid pilot with:

```bash
CONFIRM_PAID_PILOT=YES ml_pipeline/run_decoder_pilot.sh
```

The pilot retries transient RPC failures, commits each page atomically, retains
every raw transaction even when swap normalization is unsupported, and exits
nonzero if any window remains incomplete. Its verifier reconciles page counts,
pagination-token continuity, window membership, raw blobs, time bounds, decode
audit coverage, normalized-swap coverage, SQLite integrity, and final exhausted
state. Any unsupported normalization makes the
pilot fail verification, but its raw transaction remains safely stored for
parser diagnosis. A failed pilot is resumable and is never reported as complete.

Before approving selective enrichment for the full dataset, prepare a paired
ground-truth audit. The cohort is selected deterministically across transaction
activity strata and includes the densest outlier; it never uses price or future
profitability. Each selected mint receives one complete observed-history audit
window. The selective view is later reconstructed locally from that single full
fetch, so the comparison does not pay twice for the same transactions.

```bash
# Local setup only; records the supplied Helius dashboard baseline.
CREDIT_BASELINE=2471991 ml_pipeline/run_paired_enrichment_audit.sh

# Paid execution is separately and explicitly armed.
CONFIRM_PAID_AUDIT=YES CREDIT_BASELINE=2471991 \
  ml_pipeline/run_paired_enrichment_audit.sh
```

The wrapper has a fail-closed estimated and actual RPC-credit ceiling. Its
manifest lives under `data/ml_universe/audit_manifests/`. Transaction coverage
is only the first comparison: selective enrichment is not approved until later
feature-state and transition comparisons also pass.

The planner always opens a causal five-minute launch window. Later episodes
open around completed activity expansion, contraction after expansion, hard-gap
resurgence, or an outcome-independent stable control. Their preceding five
minutes are context; `decision_eligible_epoch` marks when a simulated live model
may act. Overlaps are merged, every selected episode is fully decoded, and the
same policy is applied to every graduate rather than known winners.

The executor pages exact Helius transactions in ascending time order, stores
compressed raw JSON, derives normalized pool-balance swaps, and checkpoints
after every page. It is idempotent and resumable. Transactions which cannot be
normalized remain in `exact_transactions`, allowing decode coverage and
unsupported cases to be audited instead of silently disappearing.

New tables:

- `enrichment_windows`: causal selection, pre-roll boundary, action boundary,
  estimated volume, and a legacy transaction-budget field ignored by v3.
- `enrichment_window_scans`: cursor, credit, retry, and completion state.
- `exact_transactions`: compressed raw transaction source of truth.
- `enrichment_window_transactions`: overlap-safe window membership.
- `exact_swaps`: normalized buy/sell flow in the pool quote asset.

### 6. Construct causal rolling observations

At each time slice, compute features using only transactions at or before that
time. Candidate feature families include:

- price, market cap, liquidity, returns, drawdowns, and distance from highs;
- buy/sell volume, net flow, buy share, and acceleration over several windows;
- transaction, buyer, seller, and net-buyer counts;
- wallet/batch concentration and initial/remaining bundled-supply estimates;
- 1m/5m Heikin Ashi state and candle structure;
- campaign age, time since migration, prior-campaign context, and activity
  regime.

Future data must never enter an observation row.

The versioned trajectory-v2 contract and auditable reference implementation are
in `model_contract.py` and `trajectory_features_v2.py`. They currently declare
139 scalar inputs across coin state, price path, flow, participation, candles,
bundle state, and experimental market context. A missing source produces an
explicit missing value; it never changes the row shape or becomes zero.

Bundle state is a separate two-stage process:

```bash
# Static launch evidence only. Does not query present-day token balances.
python3 ml_pipeline/backfill_bundle_fingerprints.py \
  --start-date 2026-08-24 --days 1 --dry-run

# Dynamic known-owner history. Dry run unless --execute is supplied.
python3 ml_pipeline/backfill_bundle_state.py \
  --start-date 2026-08-24 --days 1
```

The dynamic value is a causal lower bound. It follows the initially identified
owners and discovered token accounts through `t`. If wallet/token-account
history is not complete through `t`, `bundle_state_available=0` and all dynamic
bundle values remain missing. The pool archive alone is never treated as proof
of historical ownership, and the current live balance is never backfilled into
an older observation.

### 7. Define trajectory targets

Targets describe concrete future paths over several horizons rather than a
vague profitable-coin label: future upside/downside, ordering of barriers,
continuation versus churn, rug/collapse risk, and time to those outcomes. Exact
targets are versioned separately from raw observations so they can change
without re-fetching transactions.

### 8. Train and evaluate chronologically

- Use walk-forward splits: train on earlier days and evaluate on later unseen
  days.
- Never randomly mix future campaigns into the training history.
- Evaluate action outcomes such as fund, wait, reject, hold, and exit—not merely
  classifier accuracy.
- Track runner-MFE capture, average/total loss, drawdown, calibration, turnover,
  and simulated portfolio growth across winners and the much larger loser set.

### 9. Integrate decisions without discarding safety

- ML supplies dynamic probabilities and trade-action decisions.
- Deterministic code retains accounting, position limits, execution mechanics,
  and narrowly defined catastrophic safeguards.
- Existing handcrafted indicators remain available as model inputs; they should
  not simultaneously act as an overlapping maze of decision guards.

### 10. Keep discovery separate from trajectory prediction

- Graduation monitoring provides complete new-pair coverage.
- Jupiter, Fomo-router activity, and other radars can surface attention and old
  resurgences.
- Jupiter is an input, not ground truth for the tradable universe.
- Historical Jupiter/Fomo discovery timestamps generally cannot be reconstructed
  exactly. Do not claim that the trajectory model measures missed-discovery
  performance unless the wake-up source and timestamp were actually recorded.

### Cost discipline

1. Migrations and signature-only activity maps are the inexpensive exploration
   layer.
2. Campaign clustering and structural validation are local and cost zero Helius
   credits.
3. Exact transaction decoding is the expensive layer and runs only over
   campaign windows plus bounded pre/post-roll.
4. Raw decoded data is retained until feature generation and auditability are
   secure; derived artifacts may be regenerated or compressed later.

### Resume and shutdown design debt

The current external spool is safe but expensive to resume. For every existing
page it reopens the metadata and compressed payload, verifies size and SHA-256,
decompresses JSON, recounts transactions, and checks the pagination-token chain.
This makes restart verification linear in all previously written pages and is
particularly slow across many small files on an external NTFS volume.

Do not weaken the current verifier while a paid batch is running. Build the
replacement alongside it and switch only after fixture and interruption tests
pass:

- atomically commit a compact per-window progress checkpoint after every page;
- store next page ordinal, continuation token, cumulative transaction count,
  last-page checksum, and a rolling chain digest;
- atomically commit a completed-window marker only after the terminal Helius
  page has been durably written;
- on a clean shutdown, verify the checkpoint plus final committed page instead
  of reopening every historical page;
- on an unclean shutdown, validate the tail and resume from the last committed
  checkpoint; an uncommitted page may be overwritten at its deterministic
  ordinal and cannot create a duplicate;
- retain an explicit full-audit mode that verifies every page independently of
  normal restart;
- implement graceful stop as supervisor quiesce, worker drain/checkpoint,
  filesystem sync, no-open-writer verification, and volume unmount.

Required tests include termination before/after payload write, termination
before/after metadata/checkpoint commit, repeated resume, truncated/corrupt tail
pages, stale locks/PIDs, unavailable archive volumes, and duplicate-free output.
The existing live decoder and supervisor files must not be edited in place while
a batch is using them; develop this as a separate version and activate it at a
planned handoff.

The isolated checkpoint implementation is in `spool_checkpoint_v2.py`, with
fixture tests in `test_spool_checkpoint_v2.py`. Activation order is strict:

1. Let the current v1 batch finish or pause it through its existing safe path.
2. Run the existing exhaustive verifier over the v1 spool.
3. Generate v2 checkpoints from that verified state as part of the same pass.
4. Start the v2 fetcher with its clean marker absent; the marker is created only
   after every worker has drained and all checkpoints have been synced.
5. Permit fast restart only when the marker matches the exact job identity and
   every window checkpoint passes tail verification.
6. After a crash, forced kill, missing marker, mismatched job, or uncertain
   volume state, fall back to exhaustive verification.
7. Before import/training, always audit the complete page/checksum/token chain;
   fast restart reduces downtime but never replaces dataset validation.

Purpose: build the Strategy 4/5 ML training universe without touching live paper
trading state.

Initial observable universe:

- Pump.fun-origin mints
- graduated / migrated off the bonding curve
- migration happened inside the requested lookback window
- lifetime market cap after migration touched at least `$150k`

The first pass is intentionally cheap and writes to a separate ML database:

```text
data/ml_universe/universe.sqlite
```

This DB is separate from live Strategy 4/5 DBs and separate from replay DBs.

## Day-by-day historical backfill

The historical backfill walks local calendar days newest-first. The default
timezone is `America/Toronto`; each day is represented as the half-open interval
from local midnight through the next local midnight.

Preview August 24, 23 and 22 without making an RPC call:

```bash
ml_pipeline/run_daily_backfill.sh \
  --start-date 2026-08-24 \
  --days 3
```

Execute the resumable backfill:

```bash
ml_pipeline/run_daily_backfill.sh \
  --start-date 2026-08-24 \
  --days 3 \
  --execute
```

The migration phase uses exact Pump.fun migration transactions. The activity
phase pages backward through each migrated pool's signatures and stores only
five-minute counts/slot bounds, not every signature. Migration and per-pool
pagination cursors are committed with each page, so rerunning the same command
continues rather than starting over.

Activity collection uses 10 coin-level workers (hard-capped at 16) and a soft
budget of 500 signature pages per pool. A pool that reaches the budget is saved
as `deferred_active`; ordinary breadth runs skip it so one hyperactive pool
cannot hold up the day. Resume those exact cursors separately with:

```bash
ml_pipeline/run_daily_backfill.sh \
  --start-date 2026-08-24 --days 1 --phase activity \
  --resume-deferred --execute
```

The original scan-time upper boundary is retained across resumes, making the
deferred result equivalent to one uninterrupted historical scan.

To override the default page budget for a smaller bounded trial:

```bash
ml_pipeline/run_daily_backfill.sh \
  --start-date 2026-08-24 --days 3 --execute \
  --max-pools 20 --max-signature-pages-per-pool 2
```

Use `--phase migrations` or `--phase activity` to run the two stages
independently. RPC request counts and estimated Helius credits are stored in
`daily_backfills` and `pool_activity_scans`.

Cluster a completed day's local activity maps with no further RPC usage:

```bash
python3 ml_pipeline/cluster_campaigns.py \
  --start-date 2026-08-24 \
  --days 1 \
  --workers 6
```

The versioned clustering algorithm separates hard inactivity gaps and quieter
background valleys that are followed by a material activity reacceleration.
Results are idempotently replaced for that algorithm version.

The first pass:

1. Pull graduated mints from a local collector SQLite `migrations` table.
2. Screen peak market cap using aggregator OHLCV, not Helius transaction replay.
3. Store only the candidate universe.
4. Use Helius later only for exact enrichment of selected windows.

## Last-day universe

If a local collector DB with `migrations` exists, use it:

Dry-run local extraction:

```bash
python3 ml_pipeline/discover_graduates.py \
  --db data/kill_trenches.sqlite \
  --ml-db data/ml_universe/universe.sqlite \
  --since-hours 24 \
  --output data/ml_universe/graduates_last_1d.csv
```

If that DB is unavailable, seed from GeckoTerminal new pools:

```bash
python3 ml_pipeline/discover_gecko_new_pools.py \
  --ml-db data/ml_universe/universe.sqlite \
  --since-hours 24 \
  --pages 10
```

Screen those graduates by cheap GeckoTerminal OHLCV:

```bash
python3 ml_pipeline/screen_peak_mcap.py \
  --ml-db data/ml_universe/universe.sqlite \
  --output data/ml_universe/peak_screen_last_1d.csv \
  --since-hours 24 \
  --min-peak-mcap 150000 \
  --execute
```

Without `--execute`, the screener prints planned requests and exits.

The screener can read directly from the ML DB. The CSV input is optional.

## ML development contract

Model development must remain auditable and incremental. Profitability is not
assumed, and additional complexity is justified only by strict out-of-sample
evidence. Before every material step, document:

The durable checklist and current model status live in `MODEL_DEVELOPMENT.md`.

- **Purpose:** the problem being solved.
- **Inputs:** exactly what information the step can observe.
- **Outputs:** the artifact or decision it produces.
- **Assumptions:** claims that remain unproven.
- **Failure modes:** ways the result could mislead us.
- **Proof:** tests or measurements required before proceeding.

Keep facts, assumptions, hypotheses, and measured results explicitly separate.
Start with simple baselines, then require more complex models to outperform them
under purged roll-forward evaluation and an untouched final holdout. Feature
construction must be causal: changing or deleting every transaction after an
observation timestamp must not change that observation's features. Historical
features must also be reproducible with the same availability and latency in
live operation.

The intended sequence is: validate causal observations, define narrowly scoped
targets, train simple baselines, train the boosted-tree challenger, evaluate by
time and market regime, test once on the untouched holdout, then run the
surviving model in live shadow mode.

### Inspectable trajectory baseline

The first prediction baseline is intentionally visible rather than a black box:

- `build_trajectory_dataset.py` emits causal five-second observations. Its
  feature formulas are defined beside the code that calculates them.
- `train_trajectory_baseline.py` trains boosted-tree probability and excursion
  baselines with chronological, mint-disjoint splits and per-mint weighting.
- Every artifact includes `MODEL_CARD.md`, full metrics/calibration in
  `model_report.json`, and a versioned `model.joblib` bundle.
- `inspect_trajectory_prediction.py` shows one mint/timestamp's probabilities,
  realized research outcome, raw inputs, definitions, and local sensitivity.
- A one-day fit is only a plumbing smoke test. It is never evidence of edge or
  eligible for deployment; real evaluation requires multi-day roll-forward
  folds plus a final untouched holdout.

The trajectory-v2 baseline uses the finalized 139-feature declaration and
keeps its 80 future targets physically separate:

```bash
PYTHONPATH=ml_pipeline .venv-ml/bin/python \
  ml_pipeline/materialize_trajectory_v2.py --workers 6 --replace

PYTHONPATH=ml_pipeline .venv-ml/bin/python \
  ml_pipeline/train_trajectory_logistic_v2.py --replace
```

`materialize_trajectory_v2.py` parallelizes independently by mint and checks
every produced row against the declared feature names. The trainer fits only
the mandatory L2 logistic baseline: four multinomial terminal-return
distributions and paired upside/downside path-event heads. It uses purged
chronological campaign splits and campaign-balanced training weights. Features
that are not causally available—such as historical bundle state before its
backfill—remain explicit NaN in the dataset and are excluded from that fit.

### Materialize the two completed ten-day archives

The raw archive is not loaded permanently into the 12 GB universe database.
Each calendar day follows a bounded, resumable sequence:

1. Validate and stream either the legacy page spool or HSP3/hybrid day archive.
2. Decode it into a temporary local SQLite source containing raw references,
   audit rows, and normalized swaps.
3. Build the causal five-second schedule and USD feature/target matrices.
4. Validate the final daily artifact and publish it atomically.
5. Delete only the reproducible temporary SQLite sources; retain external raw
   archives and compact daily model shards.

The dry run performs source discovery only:

```bash
PYTHONPATH=ml_pipeline .venv-ml/bin/python \
  ml_pipeline/prepare_archived_model_days.py \
  --universe-db data/ml_universe/universe.sqlite \
  --archive-root '/Volumes/Seagate Backup Plus Drive/ML' \
  --legacy-snapshot-dir data/ml_universe/completion_snapshots/aug14_through_aug23 \
  --start-date 2026-08-04 --end-date 2026-08-23 \
  --output-root data/ml_model/daily \
  --scratch-root data/ml_model/archive_staging
```

Add `--execute` only when ready to perform the local decode/materialization.
This stage makes no Helius requests. Completed days are independently
checksummed and skipped safely on restart. The resulting
`trajectory_daily_index.json` lets a trainer stream selected columns one day
at a time through `trajectory_dataset_index.py`, avoiding a giant merged NPZ
and preserving chronological day boundaries for walk-forward evaluation.

## Tables

- `graduated_mints`: one row per Pump.fun migrated mint/pool.
- `peak_mcap_screens`: one row per cheap OHLCV screening attempt.
- `daily_backfills`: exact day boundaries, checkpoints and RPC cost counters.
- `pool_activity_scans`: resumable per-pool signature cursors.
- `pool_activity_buckets`: coarse five-minute lifetime transaction activity.
- `activity_campaigns`: locally derived, versioned lifetime activity regimes.

## Notes

- Default supply assumption is `1_000_000_000`, matching ordinary Pump.fun
  mcap convention. The screener can also infer supply from GeckoTerminal pool
  metadata when `fdv_usd / price_usd` is available.
- This is a coarse universe filter. Exact labels/features should come later
  from Helius-enriched swaps.
