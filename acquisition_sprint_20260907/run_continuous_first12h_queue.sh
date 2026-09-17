#!/usr/bin/env bash
set -o pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"
set -a
source .env
set +a

root="$repo/acquisition_sprint_20260907/continuous_first12h"
python="$repo/.venv/bin/python"
archive="/Volumes/Seagate Backup Plus Drive/ML"
status="$root/queue_status.json"
claims="$root/claims"
part_status_root="$root/part_status"
supervisor_lease="$root/supervisor.running"
max_concurrent_parts="${MAX_CONCURRENT_PARTS:-3}"
scratch_reserve_gib="${SCRATCH_RESERVE_GIB:-30}"
part_admission_gib="${PART_ADMISSION_GIB:-5}"
commit_interval_seconds="${COMMIT_INTERVAL_SECONDS_PER_PART:-0.05}"

mkdir -p "$root/jobs" "$root/staging" "$claims" "$part_status_root"

active_pids=()
active_policies=()
active_days=()
shutdown_requested=0
credit_exhausted=0

pid_is_runnable() {
  local pid="$1" state=""
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null || return 1
  state="$(ps -o stat= -p "$pid" 2>/dev/null | tr -d ' ')"
  [[ -n "$state" && "$state" != *T* && "$state" != Z* ]]
}

owns_supervisor_lease() {
  [[ -f "$supervisor_lease/owner.pid" ]] &&
    [[ "$(tr -dc '0-9' < "$supervisor_lease/owner.pid")" == "$$" ]]
}

cleanup_supervisor_lease() {
  if owns_supervisor_lease; then
    rm -f "$supervisor_lease/owner.pid"
    rmdir "$supervisor_lease" 2>/dev/null || true
  fi
}

acquire_supervisor_lease() {
  local owner="" stale=""
  if mkdir "$supervisor_lease" 2>/dev/null; then
    printf '%s\n' "$$" > "$supervisor_lease/owner.pid"
    return 0
  fi
  [[ -f "$supervisor_lease/owner.pid" ]] &&
    owner="$(tr -dc '0-9' < "$supervisor_lease/owner.pid")"
  if pid_is_runnable "$owner"; then
    printf 'queue supervisor already running with PID %s\n' "$owner" >&2
    return 1
  fi
  stale="$supervisor_lease.stale.$(date -u +%Y%m%dT%H%M%SZ).${owner:-unknown}.$$"
  mv "$supervisor_lease" "$stale" 2>/dev/null || return 1
  mkdir "$supervisor_lease" || return 1
  printf '%s\n' "$$" > "$supervisor_lease/owner.pid"
}

acquire_supervisor_lease || exit 75

write_queue_status() {
  local state="$1"
  local active_file="$root/.active_parts.$$.tsv"
  collect_active_parts "$active_file"
  "$python" - "$status" "$state" "$max_concurrent_parts" "$scratch_reserve_gib" "$part_admission_gib" "$commit_interval_seconds" "$active_file" <<'PY'
import json, os, sys, tempfile
from datetime import datetime, timezone

path, state, concurrency, reserve, admission, commit_interval, active_path = sys.argv[1:]
active = []
with open(active_path) as handle:
    for line in handle:
        pid, policy, day = line.rstrip("\n").split("\t")
        active.append({"pid": int(pid), "policy_version": policy, "cohort_local_date": day})
value = {
    "state": state,
    "pid": os.getppid(),
    "max_concurrent_parts": int(concurrency),
    "scratch_reserve_gib": int(reserve),
    "part_admission_gib": int(admission),
    "commit_interval_seconds_per_part": float(commit_interval),
    "scratch_admission_model": "projected unfinished growth for every active part plus candidate; max archived bytes per estimated transaction times 1.25",
    "active": active,
    "policy_version": active[0]["policy_version"] if active else None,
    "cohort_local_date": active[0]["cohort_local_date"] if active else None,
    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
}
fd, temporary = tempfile.mkstemp(prefix=".queue.", suffix=".tmp", dir=os.path.dirname(path))
with os.fdopen(fd, "w") as handle:
    json.dump(value, handle, indent=2, sort_keys=True)
    handle.write("\n")
os.replace(temporary, path)
PY
  rm -f "$active_file"
}

write_part_status() {
  local policy="$1" day="$2" state="$3" pid="${4:-}"
  "$python" - "$part_status_root/$policy.json" "$policy" "$day" "$state" "$pid" <<'PY'
import json, os, sys, tempfile
from datetime import datetime, timezone

path, policy, day, state, pid = sys.argv[1:]
value = {
    "policy_version": policy,
    "cohort_local_date": day,
    "state": state,
    "pid": int(pid) if pid else None,
    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
}
fd, temporary = tempfile.mkstemp(prefix=".part.", suffix=".tmp", dir=os.path.dirname(path))
with os.fdopen(fd, "w") as handle:
    json.dump(value, handle, indent=2, sort_keys=True)
    handle.write("\n")
os.replace(temporary, path)
PY
}

claim_part() {
  local policy="$1" claim="$claims/$policy"
  if mkdir "$claim" 2>/dev/null; then
    printf '%s\n' "$$" > "$claim/owner.pid"
    return 0
  fi
  local owner=""
  [[ -f "$claim/owner.pid" ]] && owner="$(tr -dc '0-9' < "$claim/owner.pid")"
  if pid_is_runnable "$owner"; then
    return 1
  fi
  mv "$claim" "$claim.stale.$(date -u +%Y%m%dT%H%M%SZ).${owner:-unknown}" 2>/dev/null || return 1
  mkdir "$claim"
  printf '%s\n' "$$" > "$claim/owner.pid"
}

job_is_live() {
  local policy="$1" owner_file="$root/jobs/$policy/.running/owner.pid" owner=""
  [[ -f "$owner_file" ]] || return 1
  owner="$(tr -dc '0-9' < "$owner_file")"
  [[ -n "$owner" ]] && kill -0 "$owner" 2>/dev/null
}

collect_active_parts() {
  local output="$1" temporary="$output.unsorted" policy day owner_file owner i
  : > "$temporary"
  while IFS=$'\t' read -r policy day; do
    owner_file="$root/jobs/$policy/.running/owner.pid"
    if job_is_live "$policy"; then
      owner="$(tr -dc '0-9' < "$owner_file")"
      printf '%s\t%s\t%s\n' "$owner" "$policy" "$day" >> "$temporary"
    fi
  done < <(jq -r '.parts[] | select(.state!="complete") | [.policy_version,.cohort_local_date] | @tsv' "$root/progress.json")
  for ((i=0; i<${#active_pids[@]}; i++)); do
    printf '%s\t%s\t%s\n' "${active_pids[$i]}" "${active_policies[$i]}" "${active_days[$i]}" >> "$temporary"
  done
  awk -F '\t' '!seen[$2]++' "$temporary" > "$output"
  rm -f "$temporary"
}

active_count() {
  local active_file="$root/.active_count.$$.tsv" count
  collect_active_parts "$active_file"
  count="$(wc -l < "$active_file" | tr -d ' ')"
  rm -f "$active_file"
  printf '%s\n' "$count"
}

admission_ok() {
  local candidate_policy="$1" temporary="$root/.admission.$$.tmp" result=0
  [[ -f "$archive/.ml_archive_root.json" ]] || return 2
  "$python" acquisition_sprint_20260907/check_continuous_first12h_admission.py \
    --candidate-policy "$candidate_policy" --reserve-gib "$scratch_reserve_gib" \
    > "$temporary" || result=$?
  mv "$temporary" "$root/admission_status.json"
  return "$result"
}

run_part() {
  local policy="$1" day="$2" claim="$claims/$policy"
  local log="$root/jobs/${policy}.supervisor.log" result=0 self_pid
  self_pid="$("$python" -c 'import os; print(os.getppid())')"
  write_part_status "$policy" "$day" fetching "$self_pid"
  env NEWEST_DATE="$day" DAYS=1 POLICY_VERSION="$policy" WORKERS_PER_DAY=16 \
    COMPRESSION_WORKERS_PER_DAY=6 QUEUE_PAGES_PER_DAY=96 CONCURRENT_DAYS=1 \
    COMMIT_INTERVAL_SECONDS_PER_DAY="$commit_interval_seconds" \
    SCRATCH_MIN_FREE_GIB="$scratch_reserve_gib" DAY_ATTEMPTS=1 JOB_NAME="$policy" \
    JOB_ROOT="$root/jobs" SCRATCH_ROOT="$root/staging" ARCHIVE_ROOT="$archive" \
    SKIP_PLANNING=1 ml_pipeline/run_external_fetch_staged.sh >>"$log" 2>&1 || result=$?
  if [[ "$result" -eq 0 ]]; then
    write_part_status "$policy" "$day" complete
  elif tail -n 200 "$log" | grep -Eqi 'insufficient credit|credit.*exhaust|quota.*exhaust|payment required'; then
    write_part_status "$policy" "$day" credit_exhausted
    printf '%s\n' "$policy" > "$root/credit_exhausted"
  else
    write_part_status "$policy" "$day" failed
  fi
  rm -f "$claim/owner.pid"
  rmdir "$claim" 2>/dev/null || true
  return "$result"
}

request_shutdown() {
  shutdown_requested=1
  local pid
  for pid in ${active_pids[@]+"${active_pids[@]}"}; do
    kill -TERM "$pid" 2>/dev/null || true
  done
}
trap request_shutdown INT TERM
trap cleanup_supervisor_lease EXIT

reap_finished() {
  local new_pids=() new_policies=() new_days=()
  local i pid result
  for ((i=0; i<${#active_pids[@]}; i++)); do
    pid="${active_pids[$i]}"
    if kill -0 "$pid" 2>/dev/null; then
      new_pids+=("$pid")
      new_policies+=("${active_policies[$i]}")
      new_days+=("${active_days[$i]}")
    else
      result=0
      wait "$pid" || result=$?
      if [[ "$result" -ne 0 ]] && [[ -f "$root/credit_exhausted" ]]; then
        credit_exhausted=1
      fi
    fi
  done
  active_pids=("${new_pids[@]}")
  active_policies=("${new_policies[@]}")
  active_days=("${new_days[@]}")
}

rm -f "$root/credit_exhausted"
write_queue_status running
while [[ "$shutdown_requested" -eq 0 && "$credit_exhausted" -eq 0 ]]; do
  if ! owns_supervisor_lease; then
    printf 'queue supervisor lease lost; refusing further launches\n' >&2
    exit 75
  fi
  "$python" acquisition_sprint_20260907/refresh_continuous_first12h_progress.py >/dev/null
  reap_finished

  remaining="$(jq '[.parts[] | select(.state!="complete")] | length' "$root/progress.json")"
  current_active="$(active_count)"
  if [[ "$remaining" -eq 0 && "$current_active" -eq 0 ]]; then
    write_queue_status complete
    exit 0
  fi

  admission_blocked=0
  while [[ "$(active_count)" -lt "$max_concurrent_parts" ]]; do
    candidate=""
    admission_blocked=1
    while IFS=$'\t' read -r policy day; do
      [[ -n "$policy" ]] || continue
      owns_supervisor_lease || break
      claim_part "$policy" || continue
      if job_is_live "$policy"; then
        rm -f "$claims/$policy/owner.pid"
        rmdir "$claims/$policy" 2>/dev/null || true
        continue
      fi
      if admission_ok "$policy"; then
        candidate="$policy"$'\t'"$day"
        admission_blocked=0
        break
      fi
      rm -f "$claims/$policy/owner.pid"
      rmdir "$claims/$policy" 2>/dev/null || true
    done < <(jq -r '.parts | sort_by(.estimated_transactions)[] | select(.state!="complete") | [.policy_version,.cohort_local_date] | @tsv' "$root/progress.json")
    [[ -n "$candidate" ]] || break
    policy="${candidate%%$'\t'*}"
    day="${candidate#*$'\t'}"
    run_part "$policy" "$day" &
    pid=$!
    active_pids+=("$pid")
    active_policies+=("$policy")
    active_days+=("$day")
    write_queue_status running
  done

  if [[ "$credit_exhausted" -eq 1 ]]; then
    break
  elif [[ ! -f "$archive/.ml_archive_root.json" ]]; then
    write_queue_status waiting_for_mount
  elif [[ "$admission_blocked" -eq 1 ]]; then
    write_queue_status waiting_for_resources
  else
    write_queue_status running
  fi
  sleep 2
done

if [[ "$credit_exhausted" -eq 1 ]]; then
  write_queue_status credit_exhausted
  exit 42
fi
write_queue_status interrupted
exit 130
