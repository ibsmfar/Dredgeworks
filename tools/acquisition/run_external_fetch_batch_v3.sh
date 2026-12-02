#!/usr/bin/env bash
set -uo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

python_bin="${PYTHON_BIN:-$repo_dir/.venv/bin/python}"
newest_date="${NEWEST_DATE:-2026-08-13}"
days="${DAYS:-21}"
policy="${POLICY_VERSION:-causal_enrichment_v4_information}"
archive_root="${ARCHIVE_ROOT:-/Volumes/Seagate Backup Plus Drive/ML}"
spool_dir="${SPOOL_DIR:-$archive_root/raw_sharded_spool}"
workers_per_day="${WORKERS_PER_DAY:-24}"
compression_workers="${COMPRESSION_WORKERS_PER_DAY:-4}"
queue_pages="${QUEUE_PAGES_PER_DAY:-64}"
commit_pages="${COMMIT_PAGES_PER_DAY:-16}"
commit_interval_seconds="${COMMIT_INTERVAL_SECONDS_PER_DAY:-0.5}"
concurrent_days="${CONCURRENT_DAYS:-7}"
day_attempts="${DAY_ATTEMPTS:-5}"
retry_delay_seconds="${RETRY_DELAY_SECONDS:-20}"
archive_format="helius-sharded-page-v3"
job_name="${JOB_NAME:-external_fetch_v3_${newest_date}_${days}d_${policy}}"
job_root="${JOB_ROOT:-$repo_dir/data/ml_universe/jobs}"
job_dir="$job_root/$job_name"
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
if [[ "$concurrent_days" -lt 1 || "$concurrent_days" -gt 14 ]]; then
  printf 'CONCURRENT_DAYS must be between 1 and 14\n' >&2
  exit 1
fi
if [[ "$workers_per_day" -lt 1 || "$workers_per_day" -gt 64 ]]; then
  printf 'WORKERS_PER_DAY must be between 1 and 64\n' >&2
  exit 1
fi

active_pids=()
shutdown_requested=0
cleanup() {
  if [[ -f "$lock_dir/owner.pid" ]] && [[ "$(cat "$lock_dir/owner.pid")" == "$$" ]]; then
    rm -f "$lock_dir/owner.pid"
    rmdir "$lock_dir" 2>/dev/null || true
  fi
}
request_shutdown() {
  shutdown_requested=1
  if [[ "${#active_pids[@]}" -gt 0 ]]; then
    for child in "${active_pids[@]}"; do
      kill -TERM "$child" 2>/dev/null || true
    done
  fi
}
wait_for_pid() {
  local child="$1"
  local result=0
  # Short polling keeps zsh responsive to INT/TERM.  A blocking `wait` can
  # defer traps until a long-running child exits, defeating graceful pause.
  while kill -0 "$child" 2>/dev/null; do
    sleep 0.2
  done
  wait "$child" || result=$?
  return "$result"
}
trap cleanup EXIT
trap request_shutdown INT TERM

mkdir -p "$job_dir" "$spool_dir"
if [[ "$day_attempts" -lt 1 ]]; then
  printf 'DAY_ATTEMPTS must be positive\n' >&2
  exit 1
fi

# The lock is owned by an explicit PID.  A dead owner's lock is preserved by
# renaming it, never silently deleted.  A live owner always wins, preventing a
# duplicate batch from writing the same logical pages concurrently.
if ! mkdir "$lock_dir" 2>/dev/null; then
  lock_owner=""
  if [[ -f "$lock_dir/owner.pid" ]]; then
    lock_owner="$(tr -dc '0-9' < "$lock_dir/owner.pid")"
  fi
  if [[ -n "$lock_owner" ]] && kill -0 "$lock_owner" 2>/dev/null; then
    printf 'job already running with PID %s: %s\n' "$lock_owner" "$lock_dir" >&2
    exit 1
  fi
  stale_lock="$job_dir/.running.stale.$(date -u +%Y%m%dT%H%M%SZ).${lock_owner:-unknown}"
  if ! mv "$lock_dir" "$stale_lock"; then
    printf 'could not preserve stale job lock: %s\n' "$lock_dir" >&2
    exit 1
  fi
  mkdir "$lock_dir"
fi
printf '%s\n' "$$" > "$lock_dir/owner.pid.tmp"
mv "$lock_dir/owner.pid.tmp" "$lock_dir/owner.pid"

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

started_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
write_job() {
  local state="$1"
  local failures="${2:-0}"
  local finished="${3:-}"
  "$python_bin" - "$job_dir/job.json" "$state" "$started_utc" "$finished" \
    "$newest_date" "$days" "$policy" "$spool_dir" "$workers_per_day" \
    "$compression_workers" "$queue_pages" "$concurrent_days" "$day_attempts" \
    "$archive_format" "$failures" "$$" "$commit_pages" \
    "$commit_interval_seconds" <<'PY'
import json, os, sys, tempfile
(
 path,status,started,finished,newest,days,policy,spool,workers,compressors,
 queue_pages,concurrent_days,attempts,archive_format,failures,pid,
 commit_pages,commit_interval_seconds
) = sys.argv[1:]
value = {
 "status": status, "started_at_utc": started, "newest_date": newest,
 "days": int(days), "policy_version": policy, "spool_dir": spool,
 "archive_format": archive_format, "workers_per_day": int(workers),
 "compression_workers_per_day": int(compressors),
 "queue_pages_per_day": int(queue_pages),
 "commit_pages_per_day": int(commit_pages),
 "commit_interval_seconds_per_day": float(commit_interval_seconds),
 "concurrent_days": int(concurrent_days), "credit_cap": None,
 "day_attempts": int(attempts), "failed_days": int(failures),
 "source_data_deleted": False, "supervisor_pid": int(pid),
}
if finished:
    value["finished_at_utc"] = finished
directory = os.path.dirname(path)
fd, temporary = tempfile.mkstemp(prefix=".job.", suffix=".tmp", dir=directory)
try:
    with os.fdopen(fd, "w") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY
}

write_job planning
if [[ "$shutdown_requested" -ne 0 ]]; then
  finished_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  write_job interrupted 0 "$finished_utc"
  exit 130
fi
plan_tmp="$job_dir/.plan.$$.tmp"
"$python_bin" ml_pipeline/plan_enrichment_windows.py \
  --start-date "$newest_date" --days "$days" --workers 8 \
  --policy-version "$policy" --write-plan \
  > "$plan_tmp" &
active_pids=("$!")
if [[ "$shutdown_requested" -ne 0 ]]; then
  kill -TERM "${active_pids[0]}" 2>/dev/null || true
fi
plan_result=0
wait_for_pid "${active_pids[0]}" || plan_result=$?
active_pids=()
if [[ "$shutdown_requested" -ne 0 ]]; then
  finished_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  write_job interrupted 0 "$finished_utc"
  exit 130
fi
if [[ "$plan_result" -ne 0 ]]; then
  finished_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  write_job partial 1 "$finished_utc"
  printf 'window planning failed with exit %s\n' "$plan_result" >&2
  exit "$plan_result"
fi
mv "$plan_tmp" "$job_dir/plan.json"

if [[ ! -f "$job_dir/processes.csv" ]]; then
  printf '%s\n' "date,pid,status,log" > "$job_dir/processes.csv"
fi
write_job fetching

failures=0
offset=0
while [[ "$offset" -lt "$days" && "$shutdown_requested" -eq 0 ]]; do
  active_pids=()
  active_dates=()
  launched=0
  while [[ "$launched" -lt "$concurrent_days" && "$offset" -lt "$days" ]]; do
    process_date="$(date -j -v-"${offset}"d -f '%Y-%m-%d' "$newest_date" '+%Y-%m-%d')"
    log_path="$job_dir/fetch_${process_date}.jsonl"
    exit_path="$job_dir/fetch_${process_date}.exit"
    (
      attempt_pid=""
      attempt_shutdown=0
      stop_attempt() {
        attempt_shutdown=1
        if [[ -n "$attempt_pid" ]]; then
          kill -TERM "$attempt_pid" 2>/dev/null || true
        fi
      }
      trap stop_attempt INT TERM
      result=1
      for ((attempt=1; attempt<=day_attempts; attempt++)); do
        if [[ "$attempt_shutdown" -ne 0 ]]; then
          exit 130
        fi
        printf '{"batch_attempt":%s,"event":"attempt_started"}\n' "$attempt" \
          >> "$log_path"
        "$python_bin" ml_pipeline/spool_enrichment_sharded.py \
          --spool-dir "$spool_dir" \
          --policy-version "$policy" \
          --start-date "$process_date" --days 1 \
          --workers "$workers_per_day" \
          --compression-workers "$compression_workers" \
          --queue-pages "$queue_pages" \
          --commit-pages "$commit_pages" \
          --commit-interval-seconds "$commit_interval_seconds" \
          --retries 5 --timeout 30 --execute \
          >> "$log_path" 2>&1 &
        attempt_pid=$!
        if [[ "$attempt_shutdown" -ne 0 ]]; then
          kill -TERM "$attempt_pid" 2>/dev/null || true
        fi
        wait_for_pid "$attempt_pid"
        result=$?
        attempt_pid=""
        if [[ "$attempt_shutdown" -ne 0 ]]; then
          exit 130
        fi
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
    active_pids+=("$child_pid")
    active_dates+=("$process_date")
    if [[ "$shutdown_requested" -ne 0 ]]; then
      kill -TERM "$child_pid" 2>/dev/null || true
    fi
    printf '%s,%s,running,%s\n' "$process_date" "$child_pid" "$log_path" \
      >> "$job_dir/processes.csv"
    offset=$((offset + 1))
    launched=$((launched + 1))
  done

  for index in "${!active_pids[@]}"; do
    if ! wait_for_pid "${active_pids[$index]}"; then
      failures=$((failures + 1))
    fi
  done
done

finished_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
final_status="complete"
if [[ "$shutdown_requested" -ne 0 ]]; then
  final_status="interrupted"
elif [[ "$failures" -ne 0 ]]; then
  final_status="partial"
fi
write_job "$final_status" "$failures" "$finished_utc"
printf 'fetch_batch_status=%s failed_days=%s job_dir=%s\n' \
  "$final_status" "$failures" "$job_dir"
if [[ "$final_status" == "interrupted" ]]; then
  exit 130
fi
exit "$failures"
