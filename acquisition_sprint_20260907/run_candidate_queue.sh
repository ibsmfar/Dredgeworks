#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"
set -a
source .env
set +a
root="$repo/acquisition_sprint_20260907"
archive="/Volumes/Seagate Backup Plus Drive/ML"
policy="acq_s4_jupiter_continuous_24h_v1"
python="$repo/.venv/bin/python"

"$python" "$root/build_candidate_manifest.py" >> "$root/candidate_plan.log" 2>&1
"$python" -m rl_trader.historical_plan \
  --universe-db data/ml_universe/universe.sqlite \
  --candidate-manifest "$root/candidate_population.json" \
  --output "$root/candidate_fetch_plan.json" \
  --policy-version "$policy" --horizon-seconds 86400 \
  --precontext-seconds 2592000 --maximum-market-cap-usd 1000000000000000 \
  --coverage-policy causal_enrichment_v4_information \
  --coverage-policy rl_curve_source_v1 \
  --fetch-uncovered-intervals --write-plan >> "$root/candidate_plan.log" 2>&1

exec "$python" "$root/retry_command.py" \
  --status "$root/candidate_queue_status.json" \
  --log "$root/candidate_queue.log" --stage fetch_archive \
  --mount-marker "$archive/.ml_archive_root.json" -- \
  env NEWEST_DATE=2026-08-26 DAYS=14 POLICY_VERSION="$policy" \
    WORKERS_PER_DAY=16 COMPRESSION_WORKERS_PER_DAY=4 QUEUE_PAGES_PER_DAY=96 \
    CONCURRENT_DAYS=1 SCRATCH_MIN_FREE_GIB=30 DAY_ATTEMPTS=5 \
    JOB_NAME=acq_s4_jupiter_continuous_24h_v1 \
    JOB_ROOT="$root/jobs" SCRATCH_ROOT="$root/staging" ARCHIVE_ROOT="$archive" \
    SKIP_PLANNING=1 ml_pipeline/run_external_fetch_staged.sh
