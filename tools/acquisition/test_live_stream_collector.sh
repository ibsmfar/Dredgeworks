#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"

cargo fmt --manifest-path ml_pipeline/live_stream_collector/Cargo.toml --check
bash -n \
  ml_pipeline/build_live_stream_collector.sh \
  ml_pipeline/run_live_stream_collector.sh \
  ml_pipeline/stop_live_stream_collector.sh \
  ml_pipeline/status_live_stream_collector.sh
python3 -m py_compile \
  ml_pipeline/normalize_live_stream.py \
  ml_pipeline/test_live_stream_schema.py \
  ml_pipeline/test_live_stream_normalization.py

ml_pipeline/build_live_stream_collector.sh test
python3 ml_pipeline/test_live_stream_schema.py

fixture_db="${ML_LIVE_FIXTURE_DB:-data/ml_universe/live_stream.sqlite}"
if [[ -f "$fixture_db" ]]; then
  python3 ml_pipeline/test_live_stream_normalization.py --fixture-db "$fixture_db"
else
  printf 'SKIP: live normalization fixture not found: %s\n' "$fixture_db"
fi

printf 'PASS: live collector offline test suite\n'
