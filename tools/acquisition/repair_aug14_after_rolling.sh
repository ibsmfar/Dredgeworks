#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

main_pid="${MAIN_ROLLING_PID:-96992}"
while kill -0 "$main_pid" 2>/dev/null; do sleep 30; done

python_bin="$repo_dir/.venv-ml/bin/python"
policy="causal_enrichment_v4_information"
job_dir="$repo_dir/data/ml_model/jobs/rolling_model_archive_aug05_aug23"
status="$job_dir/status.csv"
archive_root="/Volumes/Seagate Backup Plus Drive/ML"

for day in 2026-08-14 2026-08-15 2026-08-17 2026-08-18; do
  log="$job_dir/${day}.repair.log"
  snapshot="$repo_dir/data/ml_universe/jobs/external_fetch_2026-08-23_10d_causal_enrichment_v4_information/legacy_completion/legacy_completed_${day}.json"
  cache_manifest="$repo_dir/data/ml_model/refetch_bulk/$policy/${day}.manifest.json"
  reference="$repo_dir/data/ml_model/daily/reference/sol_usd_${day}_context6h.json"
  output="$repo_dir/data/ml_model/daily/$day/trajectory_v3_usd.npz"

  if [[ ! -f "$reference" ]]; then
    bounds="$($python_bin - "$day" <<'PY'
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
day = date.fromisoformat(sys.argv[1])
zone = ZoneInfo("America/Toronto")
start = datetime.combine(day, time.min, zone) - timedelta(hours=6)
end = datetime.combine(day + timedelta(days=1), time.min, zone)
def iso(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
print(iso(start), iso(end))
PY
)"
    start="${bounds%% *}"
    end="${bounds#* }"
    echo "$day,repair_reference,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$status"
    "$python_bin" ml_pipeline/fetch_sol_usd_candles.py \
      --start "$start" --end "$end" --output "$reference" >> "$log" 2>&1
  fi

  echo "$day,repair_materializing,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$status"
  "$python_bin" -u ml_pipeline/materialize_archive_trajectory.py \
    --universe-db data/ml_universe/universe.sqlite \
    --archive-root "$archive_root" --legacy-snapshot "$snapshot" \
    --legacy-cache-manifest "$cache_manifest" --policy-version "$policy" \
    --date "$day" --timezone America/Toronto --sol-usd "$reference" \
    --output "$output" --dataset-version "trajectory_5s_v3_usd_${day}" \
    --workers 6 --replace >> "$log" 2>&1

  "$python_bin" - "$output" <<'PY'
import hashlib, json, sys
from pathlib import Path
p = Path(sys.argv[1])
m = p.with_suffix('.manifest.json')
if not p.is_file() or not m.is_file():
    raise SystemExit("repaired artifact or manifest missing")
meta = json.loads(m.read_text())
if meta.get("artifact_sha256") != hashlib.sha256(p.read_bytes()).hexdigest():
    raise SystemExit("repaired artifact hash mismatch")
if int(meta.get("rows", 0)) <= 0:
    raise SystemExit("repaired artifact has no rows")
PY

  echo "$day,repair_archiving_raw,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$status"
  "$python_bin" ml_pipeline/archive_legacy_cache.py \
    --cache-manifest "$cache_manifest" --snapshot "$snapshot" \
    --archive-root "$archive_root" --policy-version "$policy" --date "$day" \
    --delete-source >> "$log" 2>&1
  echo "$day,complete_repaired,$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$status"
done
