#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "$repo_dir/../Cargo.toml" && ! -f "$repo_dir/Cargo.toml" ]]; then
  repo_dir="$(cd "$repo_dir/.." && pwd)"
fi
cd "$repo_dir"

python_bin="$repo_dir/.venv-ml/bin/python"
rolling_status="$repo_dir/data/ml_model/jobs/rolling_model_archive_aug05_aug23/status.csv"
job_dir="$repo_dir/data/ml_model/jobs/pre_walk_forward_review_v1"
dataset_dir="$repo_dir/data/ml_model/review/pre_walk_forward_v1/dataset"
benchmark_dir="$repo_dir/data/ml_model/review/pre_walk_forward_v1/benchmarks"
status="$job_dir/status.json"
log="$job_dir/run.log"
mkdir -p "$job_dir"

write_status() {
  local state="$1"
  "$python_bin" - "$status" "$state" <<'PY'
import json, os, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
path = Path(sys.argv[1])
value = {
    "schema_version": "pre-walk-forward-review-job-v1",
    "status": sys.argv[2],
    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
    "walk_forward_started": False,
}
fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
with os.fdopen(fd, "w") as handle:
    json.dump(value, handle, indent=2, sort_keys=True)
    handle.write("\n")
    handle.flush()
    os.fsync(handle.fileno())
os.replace(temporary, path)
PY
}

failed() {
  write_status failed
}
trap failed ERR

latest_day_status() {
  local day="$1"
  awk -F, -v day="$day" '$1 == day {value=$2} END {print value}' "$rolling_status"
}

write_status waiting_for_materialization
while true; do
  ready=1
  for number in $(seq 5 23); do
    day="2026-08-$(printf '%02d' "$number")"
    observed="$(latest_day_status "$day")"
    case "$day" in
      2026-08-14|2026-08-15|2026-08-17|2026-08-18)
        [[ "$observed" == "complete_repaired" ]] || ready=0
        ;;
      *)
        [[ "$observed" == "complete" ]] || ready=0
        ;;
    esac
  done
  [[ "$ready" -eq 1 ]] && break
  sleep 30
done

write_status preparing_and_auditing_dataset
PYTHONPATH=ml_pipeline "$python_bin" -u ml_pipeline/prepare_review_dataset.py \
  --daily-root data/ml_model/daily \
  --output-dir "$dataset_dir" \
  --verify-hashes >> "$log" 2>&1

write_status training_review_benchmarks
PYTHONPATH=ml_pipeline "$python_bin" -u ml_pipeline/train_review_benchmarks.py \
  --dataset-dir "$dataset_dir" \
  --output-dir "$benchmark_dir" \
  --linear-passes 3 >> "$log" 2>&1

write_status awaiting_user_review
trap - ERR
