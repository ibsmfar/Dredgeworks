#!/usr/bin/env bash
set -uo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

python_bin="${PYTHON_BIN:-$repo_dir/.venv/bin/python}"
newest_date="${NEWEST_DATE:-2026-08-23}"
days="${DAYS:-10}"
policy="${POLICY_VERSION:-causal_enrichment_v4_information}"
archive_root="${ARCHIVE_ROOT:-/Volumes/Seagate Backup Plus Drive/ML}"
spool_dir="${SPOOL_DIR:-$archive_root/raw_spool}"
workers_per_day="${WORKERS_PER_DAY:-16}"
day_attempts="${DAY_ATTEMPTS:-5}"
retry_delay_seconds="${RETRY_DELAY_SECONDS:-20}"
job_name="${JOB_NAME:-external_fetch_${newest_date}_${days}d_${policy}}"
job_dir="$repo_dir/data/ml_universe/jobs/$job_name"
lock_dir="$job_dir/.running"

if [[ ! -x "$python_bin" ]]; then
  printf 'missing Python runtime: %s\n' "$python_bin" >&2
  exit 1
fi
if [[ ! -f "$archive_root/.ml_archive_root.json" ]]; then
  printf 'external archive marker missing: %s\n' "$archive_root/.ml_archive_root.json" >&2
  exit 1
fi
if [[ "$days" -lt 1 || "$days" -gt 31 ]]; then
  printf 'DAYS must be between 1 and 31\n' >&2
  exit 1
fi
if [[ "$workers_per_day" -lt 1 || "$workers_per_day" -gt 64 ]]; then
  printf 'WORKERS_PER_DAY must be between 1 and 64\n' >&2
  exit 1
fi
if [[ "$day_attempts" -lt 1 ]]; then
  printf 'DAY_ATTEMPTS must be positive\n' >&2
  exit 1
fi

mkdir -p "$job_dir" "$spool_dir"
if ! mkdir "$lock_dir" 2>/dev/null; then
  printf 'job already running or stale lock exists: %s\n' "$lock_dir" >&2
  exit 1
fi
trap 'rmdir "$lock_dir" 2>/dev/null || true' EXIT

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

started_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
cat > "$job_dir/job.json" <<EOF
{
  "status": "planning",
  "started_at_utc": "$started_utc",
  "newest_date": "$newest_date",
  "days": $days,
  "policy_version": "$policy",
  "spool_dir": "$spool_dir",
  "workers_per_day": $workers_per_day,
  "credit_cap": null,
  "day_attempts": $day_attempts
}
EOF

"$python_bin" ml_pipeline/plan_enrichment_windows.py \
  --start-date "$newest_date" --days "$days" --workers 8 \
  --policy-version "$policy" --write-plan \
  > "$job_dir/plan.json"

printf '%s\n' "date,pid,status,log" > "$job_dir/processes.csv"
pids=()
dates=()

for ((offset=0; offset<days; offset++)); do
  process_date="$(date -j -v-"${offset}"d -f '%Y-%m-%d' "$newest_date" '+%Y-%m-%d')"
  log_path="$job_dir/fetch_${process_date}.jsonl"
  exit_path="$job_dir/fetch_${process_date}.exit"
  (
    result=1
    for ((attempt=1; attempt<=day_attempts; attempt++)); do
      printf '{"batch_attempt":%s,"event":"attempt_started"}\n' "$attempt" \
        >> "$log_path"
      "$python_bin" ml_pipeline/spool_enrichment_pages.py \
        --spool-dir "$spool_dir" \
        --policy-version "$policy" \
        --start-date "$process_date" --days 1 \
        --workers "$workers_per_day" --retries 5 --timeout 30 \
        --execute \
        >> "$log_path" 2>&1
      result=$?
      if [[ "$result" -eq 0 ]]; then
        break
      fi
      if [[ "$attempt" -lt "$day_attempts" ]]; then
        printf '{"batch_attempt":%s,"event":"attempt_failed","retry_in_seconds":%s}\n' \
          "$attempt" "$retry_delay_seconds" >> "$log_path"
        sleep "$retry_delay_seconds"
      fi
    done
    printf '%s\n' "$result" > "$exit_path.tmp"
    mv "$exit_path.tmp" "$exit_path"
    exit "$result"
  ) &
  child_pid=$!
  pids+=("$child_pid")
  dates+=("$process_date")
  printf '%s,%s,running,%s\n' "$process_date" "$child_pid" "$log_path" \
    >> "$job_dir/processes.csv"
done

cat > "$job_dir/job.json" <<EOF
{
  "status": "fetching",
  "started_at_utc": "$started_utc",
  "newest_date": "$newest_date",
  "days": $days,
  "policy_version": "$policy",
  "spool_dir": "$spool_dir",
  "workers_per_day": $workers_per_day,
  "credit_cap": null,
  "day_attempts": $day_attempts,
  "supervisor_pid": $$
}
EOF

failures=0
for index in "${!pids[@]}"; do
  if ! wait "${pids[$index]}"; then
    failures=$((failures + 1))
  fi
done

finished_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
status="complete"
if [[ "$failures" -ne 0 ]]; then
  status="partial"
fi
cat > "$job_dir/job.json" <<EOF
{
  "status": "$status",
  "started_at_utc": "$started_utc",
  "finished_at_utc": "$finished_utc",
  "newest_date": "$newest_date",
  "days": $days,
  "policy_version": "$policy",
  "spool_dir": "$spool_dir",
  "workers_per_day": $workers_per_day,
  "credit_cap": null,
  "day_attempts": $day_attempts,
  "failed_days": $failures,
  "source_data_deleted": false
}
EOF

printf 'fetch_batch_status=%s failed_days=%s job_dir=%s\n' \
  "$status" "$failures" "$job_dir"
exit "$failures"
