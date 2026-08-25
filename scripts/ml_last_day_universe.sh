#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_dir"

collector_db="${KT_DB_PATH:-data/kill_trenches.sqlite}"
out_dir="${ML_UNIVERSE_DIR:-data/ml_universe}"
ml_db="${ML_UNIVERSE_DB:-$out_dir/universe.sqlite}"
graduates="$out_dir/graduates_last_1d.csv"
screened="$out_dir/peak_screen_last_1d.csv"

python3 ml_pipeline/discover_graduates.py \
  --db "$collector_db" \
  --ml-db "$ml_db" \
  --since-hours 24 \
  --output "$graduates"

python3 ml_pipeline/screen_peak_mcap.py \
  --ml-db "$ml_db" \
  --input "$graduates" \
  --output "$screened" \
  --since-hours 24 \
  --min-peak-mcap 150000 \
  "$@"
