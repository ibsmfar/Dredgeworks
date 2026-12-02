#!/usr/bin/env bash
set -euo pipefail

# Run only after legacy_completion_snapshot.py has committed all ten daily
# snapshots following a clean stop of the legacy workers.
repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

source_job="$repo_dir/data/ml_universe/jobs/external_fetch_2026-08-13_10d_causal_enrichment_v4_information"
completion_dir="$source_job/legacy_completion"
for offset in {0..9}; do
  process_date="$(date -j -v-"${offset}"d -f '%Y-%m-%d' 2026-08-13 '+%Y-%m-%d')"
  [[ -f "$completion_dir/legacy_completed_${process_date}.json" ]] || {
    printf 'missing committed handoff snapshot for %s\n' "$process_date" >&2
    exit 1
  }
done

export NEWEST_DATE=2026-08-13
export DAYS=10
export POLICY_VERSION=causal_enrichment_v4_information
export JOB_NAME=external_fetch_staged_handoff_2026-08-13_10d_causal_enrichment_v4_information
export SCRATCH_ROOT="$repo_dir/data/ml_universe/staged_fetch_scratch"
export ARCHIVE_ROOT="/Volumes/Seagate Backup Plus Drive/ML"
export LEGACY_COMPLETION_DIR="$completion_dir"
export CONCURRENT_DAYS=2
export WORKERS_PER_DAY=48
export COMPRESSION_WORKERS_PER_DAY=6
export QUEUE_PAGES_PER_DAY=96
export COMMIT_PAGES_PER_DAY=32
export COMMIT_INTERVAL_SECONDS_PER_DAY=0.5

exec ./ml_pipeline/run_external_fetch_staged.sh
