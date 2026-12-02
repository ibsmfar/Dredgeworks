#!/usr/bin/env bash
set -uo pipefail

# Prepared handoff only. Do not run while the active 2026-08-13 10-day v1
# batch is writing to the external NTFS archive.
repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

export NEWEST_DATE=2026-08-03
export DAYS=11
export POLICY_VERSION=causal_enrichment_v4_information
export JOB_NAME=external_fetch_staged_2026-08-03_11d_causal_enrichment_v4_information
export SCRATCH_ROOT="$repo_dir/data/ml_universe/staged_fetch_scratch"
export ARCHIVE_ROOT="/Volumes/Seagate Backup Plus Drive/ML"
export CONCURRENT_DAYS=2
export WORKERS_PER_DAY=48
export COMPRESSION_WORKERS_PER_DAY=6
export QUEUE_PAGES_PER_DAY=96
export COMMIT_PAGES_PER_DAY=32
export COMMIT_INTERVAL_SECONDS_PER_DAY=0.5

exec ./ml_pipeline/run_external_fetch_staged.sh
