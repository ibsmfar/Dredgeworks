#!/usr/bin/env bash
set -uo pipefail

# Re-fetch exact legacy-completion snapshots into large crash-safe HSP3 shards.
# At most two dates run concurrently. A date is complete only after the shard is
# reconciled against its immutable completion snapshot and a manifest is written.

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

python_bin="${PYTHON_BIN:-$repo_dir/.venv-ml/bin/python}"
policy="${POLICY_VERSION:-causal_enrichment_v4_information}"
spool_root="${SPOOL_ROOT:-$repo_dir/data/ml_model/refetch_bulk}"
job_dir="${JOB_DIR:-$repo_dir/data/ml_model/jobs/legacy_refetch_aug05_aug23}"
workers="${WORKERS_PER_DAY:-40}"
compressors="${COMPRESSION_WORKERS_PER_DAY:-4}"
attempts="${DAY_ATTEMPTS:-4}"
lock_dir="$job_dir/.running"

mkdir -p "$job_dir" "$spool_root/$policy"
if [[ -f "$repo_dir/.env" ]]; then
  set -a
  source "$repo_dir/.env"
  set +a
fi
if ! mkdir "$lock_dir" 2>/dev/null; then
  owner="$(cat "$lock_dir/owner.pid" 2>/dev/null || true)"
  if [[ "$owner" =~ ^[0-9]+$ ]] && kill -0 "$owner" 2>/dev/null; then
    echo "legacy refetch chain already running: PID $owner" >&2
    exit 2
  fi
  mv "$lock_dir" "$job_dir/.running.stale.$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir "$lock_dir"
fi
printf '%s\n' "$$" > "$lock_dir/owner.pid"

children=()
stopping=0
cleanup() {
  if [[ "$(cat "$lock_dir/owner.pid" 2>/dev/null || true)" == "$$" ]]; then
    rm -f "$lock_dir/owner.pid"
    rmdir "$lock_dir" 2>/dev/null || true
  fi
}
stop_children() {
  stopping=1
  for pid in ${children[@]+"${children[@]}"}; do kill -TERM "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT
trap stop_children INT TERM

snapshot_for() {
  local day="$1"
  if [[ "$day" < "2026-08-14" ]]; then
    printf '%s\n' "$repo_dir/data/ml_universe/jobs/external_fetch_2026-08-13_10d_causal_enrichment_v4_information/legacy_completion/legacy_completed_${day}.json"
  else
    printf '%s\n' "$repo_dir/data/ml_universe/jobs/external_fetch_2026-08-23_10d_causal_enrichment_v4_information/legacy_completion/legacy_completed_${day}.json"
  fi
}

manifest_complete() {
  local day="$1" snapshot="$2"
  "$python_bin" - "$spool_root/$policy/${day}.manifest.json" "$snapshot" <<'PY' >/dev/null 2>&1
import hashlib,json,sys
from pathlib import Path
m=Path(sys.argv[1]); s=Path(sys.argv[2])
if not m.is_file() or not s.is_file(): raise SystemExit(1)
x=json.loads(m.read_text())
h=hashlib.sha256(s.read_bytes()).hexdigest()
raise SystemExit(0 if x.get("status")=="complete" and x.get("source_snapshot_sha256")==h else 1)
PY
}

run_day() {
  local day="$1" snapshot log result=1
  snapshot="$(snapshot_for "$day")"
  log="$job_dir/${day}.jsonl"
  [[ -f "$snapshot" ]] || { echo "missing snapshot: $snapshot" >> "$log"; return 2; }
  if manifest_complete "$day" "$snapshot"; then
    echo "{\"event\":\"already_complete\",\"date\":\"$day\"}" >> "$log"
    return 0
  fi
  for ((attempt=1; attempt<=attempts; attempt++)); do
    [[ "$stopping" -eq 0 ]] || return 130
    echo "{\"event\":\"fetch_attempt\",\"date\":\"$day\",\"attempt\":$attempt}" >> "$log"
    "$python_bin" -u ml_pipeline/spool_enrichment_sharded.py \
      --spool-dir "$spool_root" --policy-version "$policy" \
      --start-date "$day" --days 1 --workers "$workers" \
      --compression-workers "$compressors" --queue-pages 64 \
      --commit-pages 32 --commit-interval-seconds 0.5 \
      --timeout 30 --retries 5 --include-window-ids "$snapshot" --execute \
      >> "$log" 2>&1 && result=0 || result=$?
    [[ "$result" -eq 0 ]] || { sleep 10; continue; }
    "$python_bin" ml_pipeline/build_legacy_ingestion_cache.py \
      --snapshot "$snapshot" --output-dir "$spool_root/$policy" \
      --name "$day" --finalize-existing >> "$log" 2>&1 \
      && result=0 || result=$?
    [[ "$result" -eq 0 ]] && manifest_complete "$day" "$snapshot" && return 0
    sleep 10
  done
  return "$result"
}

printf 'date,status,pid,updated_utc\n' > "$job_dir/status.csv.tmp"
mv "$job_dir/status.csv.tmp" "$job_dir/status.csv"

# August 5 and 6 were launched immediately before this supervisor. Wait for
# those exact PIDs, then reconcile/retry them through the same path.
for existing in "2026-08-05:${EXISTING_AUG05_PID:-}" "2026-08-06:${EXISTING_AUG06_PID:-}"; do
  day="${existing%%:*}"; pid="${existing#*:}"
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    while kill -0 "$pid" 2>/dev/null; do sleep 2; done
  fi
done

dates=()
for n in $(seq 5 23); do dates+=("2026-08-$(printf '%02d' "$n")"); done
failures=0
for ((i=0; i<${#dates[@]} && stopping==0; i+=2)); do
  children=()
  batch_dates=()
  for j in 0 1; do
    index=$((i+j)); [[ "$index" -lt "${#dates[@]}" ]] || continue
    day="${dates[$index]}"
    run_day "$day" &
    pid=$!; children+=("$pid"); batch_dates+=("$day")
    printf '%s,running,%s,%s\n' "$day" "$pid" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
  done
  for index in "${!children[@]}"; do
    pid="${children[$index]}"; day="${batch_dates[$index]}"
    result=0; wait "$pid" || result=$?
    if [[ "$result" -eq 0 ]]; then state=complete; else state=failed; failures=$((failures+1)); fi
    printf '%s,%s,%s,%s\n' "$day" "$state" "$pid" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
  done
done
children=()

if [[ "$stopping" -ne 0 ]]; then status=interrupted
elif [[ "$failures" -ne 0 ]]; then status=partial
else status=complete
fi
printf '{"status":"%s","failed_days":%s,"finished_at_utc":"%s"}\n' \
  "$status" "$failures" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$job_dir/result.json.tmp"
mv "$job_dir/result.json.tmp" "$job_dir/result.json"
[[ "$status" == complete ]]
