#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
job_name="${1:-external_fetch_2026-08-23_10d_causal_enrichment_v4_information}"
job_dir="$repo_dir/data/ml_universe/jobs/$job_name"

if [[ ! -f "$job_dir/job.json" ]]; then
  printf 'job not found: %s\n' "$job_dir" >&2
  exit 1
fi

cat "$job_dir/job.json"
printf '\n%-12s %-8s %-10s %s\n' DATE PID STATE LAST_RESULT
if [[ -f "$job_dir/processes.csv" ]]; then
  tail -n +2 "$job_dir/processes.csv" | while IFS=, read -r process_date pid recorded log_path; do
    state="finished"
    if kill -0 "$pid" 2>/dev/null; then
      state="running"
    fi
    result="$(tail -n 1 "$log_path" 2>/dev/null || true)"
    printf '%-12s %-8s %-10s %s\n' "$process_date" "$pid" "$state" "$result"
  done
else
  printf '%s\n' '(planning; no day workers launched yet)'
fi

spool_dir="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["spool_dir"])' "$job_dir/job.json")"
if [[ "${STATUS_INCLUDE_DISK:-0}" == "1" ]]; then
  du -sh "$spool_dir" 2>/dev/null || true
fi
