#!/usr/bin/env bash
set -uo pipefail

# Convert each completed legacy refetch to a model-ready causal artifact, then
# archive and remove only the verified local raw cache.

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"
python_bin="${PYTHON_BIN:-$repo_dir/.venv-ml/bin/python}"
policy="${POLICY_VERSION:-causal_enrichment_v4_information}"
cache_root="${CACHE_ROOT:-$repo_dir/data/ml_model/refetch_bulk/$policy}"
archive_root="${ARCHIVE_ROOT:-/Volumes/Seagate Backup Plus Drive/ML}"
output_root="${OUTPUT_ROOT:-$repo_dir/data/ml_model/daily}"
job_dir="${JOB_DIR:-$repo_dir/data/ml_model/jobs/rolling_model_archive_aug05_aug23}"
lock_dir="$job_dir/.running"

mkdir -p "$job_dir" "$output_root/reference"
if ! mkdir "$lock_dir" 2>/dev/null; then
  owner="$(cat "$lock_dir/owner.pid" 2>/dev/null || true)"
  if [[ "$owner" =~ ^[0-9]+$ ]] && kill -0 "$owner" 2>/dev/null; then
    echo "rolling model/archive job already running: PID $owner" >&2; exit 2
  fi
  mv "$lock_dir" "$job_dir/.running.stale.$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir "$lock_dir"
fi
echo $$ > "$lock_dir/owner.pid"
stopping=0
child=""
cleanup() { rm -f "$lock_dir/owner.pid"; rmdir "$lock_dir" 2>/dev/null || true; }
stop() { stopping=1; [[ -z "$child" ]] || kill -TERM "$child" 2>/dev/null || true; }
trap cleanup EXIT
trap stop INT TERM

snapshot_for() {
  local day="$1"
  if [[ "$day" < "2026-08-14" ]]; then
    echo "$repo_dir/data/ml_universe/jobs/external_fetch_2026-08-13_10d_causal_enrichment_v4_information/legacy_completion/legacy_completed_${day}.json"
  else
    echo "$repo_dir/data/ml_universe/jobs/external_fetch_2026-08-23_10d_causal_enrichment_v4_information/legacy_completion/legacy_completed_${day}.json"
  fi
}
artifact_valid() {
  "$python_bin" - "$1" <<'PY' >/dev/null 2>&1
import hashlib,json,sys
from pathlib import Path
p=Path(sys.argv[1]); m=p.with_suffix('.manifest.json')
if not p.is_file() or not m.is_file(): raise SystemExit(1)
x=json.loads(m.read_text()); h=hashlib.sha256(p.read_bytes()).hexdigest()
raise SystemExit(0 if x.get('artifact_sha256')==h and int(x.get('rows',0))>0 else 1)
PY
}
run_logged() {
  local log="$1"; shift
  "$@" >> "$log" 2>&1 & child=$!
  result=0; wait "$child" || result=$?; child=""
  return "$result"
}

echo 'date,status,updated_utc' > "$job_dir/status.csv.tmp"
mv "$job_dir/status.csv.tmp" "$job_dir/status.csv"

for n in $(seq 5 23); do
  [[ "$stopping" -eq 0 ]] || break
  day="2026-08-$(printf '%02d' "$n")"
  snapshot="$(snapshot_for "$day")"
  cache_manifest="$cache_root/${day}.manifest.json"
  output="$output_root/$day/trajectory_v3_usd.npz"
  # Campaign windows can begin before local midnight, and trailing reference
  # features need already-completed candles before the first observation.
  reference="$output_root/reference/sol_usd_${day}_context6h.json"
  log="$job_dir/${day}.log"
  echo "$day,waiting_for_raw,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
  while [[ ! -f "$cache_manifest" && "$stopping" -eq 0 ]]; do sleep 15; done
  [[ "$stopping" -eq 0 ]] || break

  echo "$day,bundle_backfill,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
  bundle_ok=0
  for attempt in 1 2 3; do
    [[ "$stopping" -eq 0 ]] || break
    run_logged "$log" "$python_bin" ml_pipeline/backfill_bundle_fingerprints.py \
      --db data/ml_universe/universe.sqlite --start-date "$day" --days 1 \
      --workers 16 && bundle_ok=1 && break
    sleep 10
  done
  if [[ "$bundle_ok" -ne 1 ]]; then
    echo "$day,failed_bundle,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
    continue
  fi

  if [[ ! -f "$reference" ]]; then
    bounds="$($python_bin - "$day" <<'PY'
import sys
from datetime import date,datetime,time,timedelta,timezone
from zoneinfo import ZoneInfo
day=date.fromisoformat(sys.argv[1]); zone=ZoneInfo('America/Toronto')
start=datetime.combine(day,time.min,zone)-timedelta(hours=6)
end=datetime.combine(day+timedelta(days=1),time.min,zone)
def iso(value): return value.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
print(iso(start),iso(end))
PY
)"
    start="${bounds%% *}"; end="${bounds#* }"
    echo "$day,reference,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
    if ! run_logged "$log" "$python_bin" ml_pipeline/fetch_sol_usd_candles.py \
      --start "$start" --end "$end" --output "$reference"; then
      echo "$day,failed_reference,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
      continue
    fi
  fi

  if ! artifact_valid "$output"; then
    mkdir -p "$(dirname "$output")"
    echo "$day,materializing,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
    if ! run_logged "$log" "$python_bin" -u ml_pipeline/materialize_archive_trajectory.py \
      --universe-db data/ml_universe/universe.sqlite \
      --archive-root "$archive_root" --legacy-snapshot "$snapshot" \
      --legacy-cache-manifest "$cache_manifest" --policy-version "$policy" \
      --date "$day" --timezone America/Toronto --sol-usd "$reference" \
      --output "$output" --dataset-version "trajectory_5s_v3_usd_${day}" \
      --workers 6 --replace; then
      echo "$day,failed_materialize,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
      continue
    fi
  fi
  if ! artifact_valid "$output"; then
    echo "$day,failed_artifact_verify,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
    continue
  fi

  echo "$day,archiving_raw,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
  archive_args=(--cache-manifest "$cache_manifest" --snapshot "$snapshot"
    --archive-root "$archive_root" --policy-version "$policy" --date "$day" --delete-source)
  external_manifest="$archive_root/legacy_refetch_cache/$policy/$day/archive.manifest.json"
  if [[ -f "$external_manifest" ]]; then archive_args+=(--verify-existing); fi
  if ! run_logged "$log" "$python_bin" ml_pipeline/archive_legacy_cache.py "${archive_args[@]}"; then
    echo "$day,failed_archive,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
    continue
  fi
  echo "$day,complete,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$job_dir/status.csv"
done

if [[ "$stopping" -ne 0 ]]; then status=interrupted; else status=finished; fi
printf '{"status":"%s","finished_at_utc":"%s"}\n' "$status" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$job_dir/result.json.tmp"
mv "$job_dir/result.json.tmp" "$job_dir/result.json"
[[ "$status" == finished ]]
