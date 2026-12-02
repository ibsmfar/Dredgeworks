#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$(realpath "$0")")/../.." && pwd)"
LOG_DIR="${ML_LIVE_LOG_DIR:-$ROOT/data/ml_universe/live_logs}"
PID_FILE="$LOG_DIR/collector.pid"
NORMALIZER_PID_FILE="$LOG_DIR/normalizer.pid"
DB="${ML_LIVE_DB:-$ROOT/data/ml_universe/live_stream.sqlite}"
if [[ -s "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "status=running pid=$(cat "$PID_FILE")"
else
  echo "status=stopped"
fi
if [[ -s "$NORMALIZER_PID_FILE" ]] && kill -0 "$(cat "$NORMALIZER_PID_FILE")" 2>/dev/null; then
  echo "normalizer=running pid=$(cat "$NORMALIZER_PID_FILE")"
else
  echo "normalizer=stopped"
fi
if [[ -f "$DB" ]]; then
  sqlite3 "$DB" "SELECT 'graduates='||count(*) FROM graduated_mints; SELECT 'transactions='||count(*) FROM exact_transactions; SELECT 'pool_matches='||count(*) FROM live_transaction_pool_matches; SELECT 'swaps='||count(*) FROM exact_swaps; SELECT 'decode_backlog='||(SELECT count(*) FROM live_transaction_pool_matches m LEFT JOIN exact_transaction_decode_audits a ON a.signature=m.signature AND a.mint=m.mint AND a.decoder_version='pool_balance_delta_v2_native_sol_normalized' WHERE a.signature IS NULL); SELECT 'last_block_time='||COALESCE((SELECT max(block_time) FROM exact_transactions),'none'); SELECT 'last_durable_slot='||COALESCE((SELECT value FROM live_stream_state WHERE key='last_durable_slot'),'none');"
fi
tail -n 8 "$LOG_DIR/collector.log" 2>/dev/null || true
