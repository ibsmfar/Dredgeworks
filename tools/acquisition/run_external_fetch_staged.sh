#!/usr/bin/env bash
set -uo pipefail

# Fetch into internal APFS day shards, then archive only verified large files.
repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

python_bin="${PYTHON_BIN:-$repo_dir/.venv/bin/python}"
newest_date="${NEWEST_DATE:-2026-08-03}"
days="${DAYS:-11}"
policy="${POLICY_VERSION:-causal_enrichment_v4_information}"
ml_db="${ML_DB:-$repo_dir/data/ml_universe/universe.sqlite}"
archive_root="${ARCHIVE_ROOT:-/Volumes/Seagate Backup Plus Drive/ML}"
legacy_completion_dir="${LEGACY_COMPLETION_DIR:-}"
scratch_root="${SCRATCH_ROOT:-$repo_dir/data/ml_universe/staged_fetch_scratch}"
scratch_dir="$scratch_root/raw_day_shards"
workers_per_day="${WORKERS_PER_DAY:-48}"
compression_workers="${COMPRESSION_WORKERS_PER_DAY:-6}"
queue_pages="${QUEUE_PAGES_PER_DAY:-96}"
commit_pages="${COMMIT_PAGES_PER_DAY:-32}"
commit_interval="${COMMIT_INTERVAL_SECONDS_PER_DAY:-0.5}"
concurrent_days="${CONCURRENT_DAYS:-2}"
day_attempts="${DAY_ATTEMPTS:-5}"
retry_delay="${RETRY_DELAY_SECONDS:-20}"
job_name="${JOB_NAME:-external_fetch_staged_${newest_date}_${days}d_${policy}}"
job_root="${JOB_ROOT:-$repo_dir/data/ml_universe/jobs}"
skip_planning="${SKIP_PLANNING:-0}"
job_dir="$job_root/$job_name"
lock_dir="$job_dir/.running"

die() { printf '%s\n' "$*" >&2; exit 1; }
[[ -x "$python_bin" ]] || die "missing Python runtime: $python_bin"
[[ -f "$archive_root/.ml_archive_root.json" ]] || die "external archive marker missing"
[[ "$days" -ge 1 && "$days" -le 31 ]] || die "DAYS must be between 1 and 31"
[[ "$concurrent_days" -ge 1 && "$concurrent_days" -le 4 ]] || die "CONCURRENT_DAYS must be between 1 and 4"
[[ "$workers_per_day" -ge 1 && "$workers_per_day" -le 96 ]] || die "WORKERS_PER_DAY must be between 1 and 96"
[[ "$day_attempts" -ge 1 ]] || die "DAY_ATTEMPTS must be positive"

mkdir -p "$job_dir" "$scratch_dir"
scratch_device="$(df "$scratch_root" | tail -1 | awk '{print $1}')"
scratch_fs="$(diskutil info -plist "$scratch_device" 2>/dev/null | \
  plutil -extract FilesystemType raw -o - - 2>/dev/null || true)"
if [[ "$scratch_fs" != apfs && "${ALLOW_NON_APFS_SCRATCH:-0}" != 1 ]]; then
  die "scratch root must be APFS, got ${scratch_fs:-unknown}: $scratch_root"
fi
scratch_free_kib="$(df -k "$scratch_root" | tail -1 | awk '{print $4}')"
scratch_min_free_gib="${SCRATCH_MIN_FREE_GIB:-40}"
if [[ "$scratch_free_kib" -lt $((scratch_min_free_gib * 1024 * 1024)) ]]; then
  die "scratch requires at least ${scratch_min_free_gib} GiB free"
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
  for child in ${active_pids[@]+"${active_pids[@]}"}; do
    kill -TERM "$child" 2>/dev/null || true
  done
}
wait_for_pid() {
  local child="$1" result=0
  while kill -0 "$child" 2>/dev/null; do sleep 0.2; done
  wait "$child" || result=$?
  return "$result"
}
trap cleanup EXIT
trap request_shutdown INT TERM

if ! mkdir "$lock_dir" 2>/dev/null; then
  owner=""
  [[ -f "$lock_dir/owner.pid" ]] && owner="$(tr -dc '0-9' < "$lock_dir/owner.pid")"
  if [[ -n "$owner" ]] && kill -0 "$owner" 2>/dev/null; then
    die "job already running with PID $owner: $lock_dir"
  fi
  stale="$job_dir/.running.stale.$(date -u +%Y%m%dT%H%M%SZ).${owner:-unknown}"
  mv "$lock_dir" "$stale" || die "could not preserve stale lock"
  mkdir "$lock_dir"
fi
printf '%s\n' "$$" > "$lock_dir/owner.pid.tmp"
mv "$lock_dir/owner.pid.tmp" "$lock_dir/owner.pid"

if [[ -f .env ]]; then set -a; source .env; set +a; fi
started_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

write_job() {
  local status="$1" failures="${2:-0}" finished="${3:-}"
  "$python_bin" - "$job_dir/job.json" "$status" "$started_utc" "$finished" \
    "$newest_date" "$days" "$policy" "$scratch_dir" "$archive_root" \
    "$workers_per_day" "$compression_workers" "$concurrent_days" \
    "$day_attempts" "$failures" "$$" <<'PY'
import json,os,sys,tempfile
(path,status,started,finished,newest,days,policy,scratch,archive,workers,
 compressors,concurrent,attempts,failures,pid)=sys.argv[1:]
value={"status":status,"started_at_utc":started,"newest_date":newest,
 "days":int(days),"policy_version":policy,"scratch_dir":scratch,
 "archive_root":archive,"archive_format":"helius-day-archive-v1",
 "workers_per_day":int(workers),"compression_workers_per_day":int(compressors),
 "concurrent_days":int(concurrent),"day_attempts":int(attempts),
 "failed_days":int(failures),"credit_cap":None,"supervisor_pid":int(pid)}
if finished:value["finished_at_utc"]=finished
fd,tmp=tempfile.mkstemp(prefix=".job.",suffix=".tmp",dir=os.path.dirname(path))
try:
 with os.fdopen(fd,"w") as handle:
  json.dump(value,handle,indent=2,sort_keys=True);handle.write("\n")
  handle.flush();os.fsync(handle.fileno())
 os.replace(tmp,path)
finally:
 if os.path.exists(tmp):os.unlink(tmp)
PY
}

write_job planning
plan_tmp="$job_dir/.plan.$$.tmp"
if [[ "$skip_planning" == 1 ]]; then
  "$python_bin" - "$ml_db" "$policy" "$newest_date" "$days" > "$plan_tmp" <<'PY'
import json,sqlite3,sys
from datetime import date,datetime,time,timedelta
from zoneinfo import ZoneInfo
db,policy,newest,days=sys.argv[1:]
dates=[date.fromisoformat(newest)-timedelta(days=i) for i in range(int(days))]
zone=ZoneInfo("America/Toronto")
lower=int(datetime.combine(min(dates),time.min,tzinfo=zone).timestamp())
upper=int(datetime.combine(max(dates)+timedelta(days=1),time.min,tzinfo=zone).timestamp())
conn=sqlite3.connect(db)
row=conn.execute(
 "SELECT COUNT(*),COALESCE(SUM(w.estimated_transactions),0) "
 "FROM enrichment_windows w JOIN graduated_mints g ON g.mint=w.mint "
 "WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?",
 (policy,lower,upper),
).fetchone()
conn.close()
if not row[0]: raise SystemExit("SKIP_PLANNING requested but no stored windows matched")
print(json.dumps({"policy_version":policy,"stored":True,"preplanned":True,
 "windows":row[0],"estimated_transactions":row[1]},sort_keys=True))
PY
else
  "$python_bin" ml_pipeline/plan_enrichment_windows.py \
    --ml-db "$ml_db" --start-date "$newest_date" --days "$days" --workers 8 \
    --policy-version "$policy" --write-plan > "$plan_tmp" &
  active_pids=("$!")
  plan_result=0
  wait_for_pid "${active_pids[0]}" || plan_result=$?
  active_pids=()
  if [[ "$shutdown_requested" -ne 0 ]]; then
    rm -f "$plan_tmp"; write_job interrupted 0 "$(date -u +%Y-%m-%dT%H:%M:%SZ)"; exit 130
  fi
  if [[ "$plan_result" -ne 0 ]]; then
    rm -f "$plan_tmp"; write_job partial 1 "$(date -u +%Y-%m-%dT%H:%M:%SZ)"; die "window planning failed"
  fi
fi
mv "$plan_tmp" "$job_dir/plan.json"
[[ -f "$job_dir/processes.csv" ]] || printf '%s\n' 'date,pid,status,log' > "$job_dir/processes.csv"
write_job fetching

run_day() {
  local process_date="$1" log_path="$2" exit_path="$3"
  local child="" stopped=0 result=1
  stop_child() { stopped=1; [[ -z "$child" ]] || kill -TERM "$child" 2>/dev/null || true; }
  trap stop_child INT TERM
  legacy_args=()
  skip_args=()
  if [[ -n "$legacy_completion_dir" ]]; then
    legacy_snapshot="$legacy_completion_dir/legacy_completed_${process_date}.json"
    [[ -f "$legacy_snapshot" ]] || {
      printf '{"event":"missing_legacy_completion","file":%q}\n' "$legacy_snapshot" >> "$log_path"
      return 2
    }
    legacy_args=(--legacy-completion "$legacy_snapshot")
    skip_args=(--skip-window-ids "$legacy_snapshot")
  fi
  for ((attempt=1; attempt<=day_attempts; attempt++)); do
    [[ "$stopped" -eq 0 ]] || return 130
    printf '{"batch_attempt":%s,"event":"attempt_started"}\n' "$attempt" >> "$log_path"
    if "$python_bin" ml_pipeline/archive_day_shard.py \
      --ml-db "$ml_db" \
      --archive-root "$archive_root" --scratch-dir "$scratch_dir" \
      --policy-version "$policy" --date "$process_date" --verify-existing --delete-source \
      ${legacy_args[@]+"${legacy_args[@]}"} \
      >> "$log_path" 2>&1; then
      printf '0\n' > "$exit_path.tmp"; mv "$exit_path.tmp" "$exit_path"; return 0
    fi
    "$python_bin" ml_pipeline/spool_enrichment_sharded.py \
      --ml-db "$ml_db" \
      --spool-dir "$scratch_dir" --policy-version "$policy" \
      --start-date "$process_date" --days 1 --workers "$workers_per_day" \
      --compression-workers "$compression_workers" --queue-pages "$queue_pages" \
      --commit-pages "$commit_pages" --commit-interval-seconds "$commit_interval" \
      ${skip_args[@]+"${skip_args[@]}"} \
      --retries 5 --timeout 30 --execute >> "$log_path" 2>&1 &
    child=$!; wait "$child"; result=$?; child=""
    [[ "$stopped" -eq 0 ]] || return 130
    if [[ "$result" -eq 0 ]]; then
      "$python_bin" ml_pipeline/archive_day_shard.py \
        --ml-db "$ml_db" \
        --archive-root "$archive_root" --scratch-dir "$scratch_dir" \
        --policy-version "$policy" --date "$process_date" --delete-source \
        ${legacy_args[@]+"${legacy_args[@]}"} \
        >> "$log_path" 2>&1 &
      child=$!; wait "$child"; result=$?; child=""
      [[ "$stopped" -eq 0 ]] || return 130
    fi
    if [[ "$result" -eq 0 ]]; then
      printf '0\n' > "$exit_path.tmp"; mv "$exit_path.tmp" "$exit_path"; return 0
    fi
    printf '{"batch_attempt":%s,"event":"attempt_failed","retry_in_seconds":%s}\n' "$attempt" "$retry_delay" >> "$log_path"
    [[ "$attempt" -eq "$day_attempts" ]] || sleep "$retry_delay"
  done
  printf '%s\n' "$result" > "$exit_path.tmp"; mv "$exit_path.tmp" "$exit_path"
  return "$result"
}

failures=0
offset=0
while [[ "$offset" -lt "$days" && "$shutdown_requested" -eq 0 ]]; do
  active_pids=(); launched=0
  while [[ "$launched" -lt "$concurrent_days" && "$offset" -lt "$days" ]]; do
    process_date="$(date -j -v-"${offset}"d -f '%Y-%m-%d' "$newest_date" '+%Y-%m-%d')"
    log_path="$job_dir/fetch_${process_date}.jsonl"
    exit_path="$job_dir/fetch_${process_date}.exit"
    run_day "$process_date" "$log_path" "$exit_path" &
    child_pid=$!; active_pids+=("$child_pid")
    printf '%s,%s,running,%s\n' "$process_date" "$child_pid" "$log_path" >> "$job_dir/processes.csv"
    offset=$((offset+1)); launched=$((launched+1))
  done
  for child_pid in ${active_pids[@]+"${active_pids[@]}"}; do
    wait_for_pid "$child_pid" || failures=$((failures+1))
  done
done

finished_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
status=complete
[[ "$shutdown_requested" -eq 0 ]] || status=interrupted
[[ "$failures" -eq 0 || "$status" == interrupted ]] || status=partial
write_job "$status" "$failures" "$finished_utc"
printf 'fetch_batch_status=%s failed_days=%s job_dir=%s\n' "$status" "$failures" "$job_dir"
[[ "$status" != interrupted ]] || exit 130
exit "$failures"
