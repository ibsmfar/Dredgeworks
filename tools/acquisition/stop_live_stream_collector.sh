#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$(realpath "$0")")/../.." && pwd)"
LOG_DIR="${ML_LIVE_LOG_DIR:-$ROOT/data/ml_universe/live_logs}"

stop_one() {
  local name="$1" file="$2" marker="$3"
  [[ -s "$file" ]] || return 0
  local pid command
  pid="$(cat "$file")"
  if ! kill -0 "$pid" 2>/dev/null; then
    rm -f "$file"
    return 0
  fi
  command="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  if [[ "$command" != *"$marker"* ]]; then
    echo "refusing to signal $name: pid=$pid does not match $marker" >&2
    return 1
  fi
  kill -TERM "$pid"
  for _ in {1..40}; do
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$file"
      echo "stopped $name pid=$pid"
      return 0
    fi
    sleep 0.25
  done
  echo "$name did not stop within 10 seconds; left running pid=$pid" >&2
  return 1
}

stop_one collector "$LOG_DIR/collector.pid" "ml-live-stream-collector"
stop_one normalizer "$LOG_DIR/normalizer.pid" "normalize_live_stream.py"
