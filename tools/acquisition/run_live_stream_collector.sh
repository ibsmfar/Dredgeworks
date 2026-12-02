#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$(realpath "$0")")/../.." && pwd)"
LOG_DIR="${ML_LIVE_LOG_DIR:-$ROOT/data/ml_universe/live_logs}"
PID_FILE="$LOG_DIR/collector.pid"
NORMALIZER_PID_FILE="$LOG_DIR/normalizer.pid"
LOG_FILE="$LOG_DIR/collector.log"
mkdir -p "$LOG_DIR"
export RUST_LOG="${RUST_LOG:-info}"
export ML_LIVE_DB="${ML_LIVE_DB:-$ROOT/data/ml_universe/live_stream.sqlite}"
export ML_UNIVERSE_DB="${ML_UNIVERSE_DB:-$ROOT/data/ml_universe/universe.sqlite}"
BIN="$ROOT/ml_pipeline/live_stream_collector/target/release/ml-live-stream-collector"
if [[ ! -x "$BIN" ]]; then
  "$ROOT/ml_pipeline/build_live_stream_collector.sh" build --release
fi

pid_matches() {
  local file="$1" marker="$2" pid command
  [[ -s "$file" ]] || return 1
  pid="$(cat "$file")"
  kill -0 "$pid" 2>/dev/null || return 1
  command="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ "$command" == *"$marker"* ]]
}

if pid_matches "$PID_FILE" "ml-live-stream-collector"; then
  pid="$(cat "$PID_FILE")"
  collector_state="already-running"
else
  rm -f "$PID_FILE"
  nohup "$BIN" >>"$LOG_FILE" 2>&1 &
  pid=$!
  echo "$pid" >"$PID_FILE"
  collector_state="started"
fi

if pid_matches "$NORMALIZER_PID_FILE" "normalize_live_stream.py"; then
  normalizer_pid="$(cat "$NORMALIZER_PID_FILE")"
  normalizer_state="already-running"
else
  rm -f "$NORMALIZER_PID_FILE"
  nohup python3 "$ROOT/ml_pipeline/normalize_live_stream.py" --db "$ML_LIVE_DB" --watch \
    >>"$LOG_DIR/normalizer.log" 2>&1 &
  normalizer_pid=$!
  echo "$normalizer_pid" >"$NORMALIZER_PID_FILE"
  normalizer_state="started"
fi

echo "collector=$collector_state pid=$pid normalizer=$normalizer_state normalizer_pid=$normalizer_pid log=$LOG_FILE db=$ML_LIVE_DB"
