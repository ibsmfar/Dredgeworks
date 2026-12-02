#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"
python_bin="${PYTHON_BIN:-$repo_dir/.venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then
  printf 'missing_python_runtime path=%s\n' "$python_bin" >&2
  exit 1
fi

# The repository keeps the Helius RPC URL in .env. Export it for the Python
# process without printing the key into logs or command-line arguments.
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

pilot_date="${PILOT_DATE:-2026-08-24}"
policy="${POLICY_VERSION:-causal_enrichment_v4_information}"
credit_cap="${MAX_RPC_CREDITS:-20000000}"
# Each window must paginate sequentially, so use many windows concurrently.
# At observed latency, 96 workers remains comfortably below the Business
# plan's 200 RPC RPS limit while making materially better use of it.
workers="${DECODER_WORKERS:-96}"
log_dir="data/ml_universe/pilot_logs"
mkdir -p "$log_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
decode_log="$log_dir/decode_${pilot_date}_${stamp}.jsonl"
fetch_log="$log_dir/fetch_${pilot_date}_${stamp}.jsonl"
import_log="$log_dir/import_${pilot_date}_${stamp}.jsonl"
verify_log="$log_dir/verify_${pilot_date}_${stamp}.json"

# Local-only, deterministic plan generation. v3 keeps the v2 dead-gap logic
# but does not sample active windows or impose per-window transaction caps.
"$python_bin" ml_pipeline/plan_enrichment_windows.py \
  --start-date "$pilot_date" --days 1 --workers 8 \
  --policy-version "$policy" --write-plan

"$python_bin" ml_pipeline/spool_enrichment_pages.py \
  --policy-version "$policy" \
  --start-date "$pilot_date" --days 1 \
  --workers "$workers"

if [[ "${CONFIRM_PAID_PILOT:-}" != "YES" ]]; then
  printf 'pilot_prepared_no_rpc set CONFIRM_PAID_PILOT=YES to execute\n'
  exit 0
fi

"$python_bin" ml_pipeline/spool_enrichment_pages.py \
  --policy-version "$policy" \
  --start-date "$pilot_date" --days 1 \
  --workers "$workers" --retries 5 --timeout 30 \
  --max-rpc-credits "$credit_cap" --execute \
  | tee "$fetch_log"

"$python_bin" ml_pipeline/import_enrichment_spool.py \
  --policy-version "$policy" \
  --start-date "$pilot_date" --days 1 \
  --workers "${IMPORT_WORKERS:-16}" \
  | tee "$import_log"

"$python_bin" ml_pipeline/verify_enrichment_decode.py \
  --policy-version "$policy" \
  --start-date "$pilot_date" --days 1 \
  --verify-blobs all \
  | tee "$verify_log"

printf 'pilot_complete fetch_log=%s import_log=%s verify_log=%s\n' \
  "$fetch_log" "$import_log" "$verify_log"
