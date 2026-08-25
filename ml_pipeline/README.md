# ML data pipeline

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
  --start-date 2026-08-24 --days 1

# Persist the versioned plan, still with zero network/RPC usage.
python3 ml_pipeline/plan_enrichment_windows.py \
  --start-date 2026-08-24 --days 1 --write-plan

# Zero-credit fetch preview for the stored plan.
python3 ml_pipeline/decode_enrichment_windows.py \
  --policy-version causal_enrichment_v1

# Actual fetching requires both --execute and an explicit hard credit bound.
python3 ml_pipeline/decode_enrichment_windows.py \
  --policy-version causal_enrichment_v1 \
  --workers 4 --max-rpc-credits 10000 --execute
```

The planner always opens a bounded launch window. A later window opens only
when a completed coarse bucket would have causally revealed renewed activity.
Its preceding five minutes are stored as context, while
`decision_eligible_epoch` marks the point at which a simulated live model may
act. Overlapping windows are merged, transaction caps are explicit, and the
same policy is applied to every graduate rather than known winners.

The executor pages exact Helius transactions in ascending time order, stores
compressed raw JSON, derives normalized pool-balance swaps, and checkpoints
after every page. It is idempotent and resumable. Transactions which cannot be
normalized remain in `exact_transactions`, allowing decode coverage and
unsupported cases to be audited instead of silently disappearing.

New tables:

- `enrichment_windows`: causal selection, pre-roll boundary, action boundary,
  estimated volume, and hard transaction budget.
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
