# ML data pipeline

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
