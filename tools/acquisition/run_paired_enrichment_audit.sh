#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$repo_dir"
python_bin="${PYTHON_BIN:-$repo_dir/.venv/bin/python}"
pilot_date="${PILOT_DATE:-2026-08-24}"
selective_policy="${SELECTIVE_POLICY:-causal_enrichment_v4_information}"
audit_policy="${AUDIT_POLICY:-paired_audit_full_v1_${pilot_date//-/}}"
credit_baseline="${CREDIT_BASELINE:-2471991}"
credit_cap="${MAX_RPC_CREDITS:-5000000}"
workers="${DECODER_WORKERS:-96}"
log_dir="data/ml_universe/pilot_logs"
mkdir -p "$log_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"

# This stage is local-only and safe to run repeatedly before paid fetching.
"$python_bin" ml_pipeline/prepare_paired_enrichment_audit.py \
  --date "$pilot_date" \
  --selective-policy "$selective_policy" \
  --audit-policy "$audit_policy" \
  --per-stratum "${AUDIT_PER_STRATUM:-3}" \
  --credit-baseline "$credit_baseline" \
  --max-estimated-credits "$credit_cap" \
  --write-plan

"$python_bin" ml_pipeline/spool_enrichment_pages.py \
  --policy-version "$audit_policy" --start-date "$pilot_date" --days 1 \
  --workers "$workers"

if [[ "${CONFIRM_PAID_AUDIT:-}" != "YES" ]]; then
  printf 'paired_audit_prepared_no_rpc set CONFIRM_PAID_AUDIT=YES to execute\n'
  exit 0
fi

if [[ ! -f .env ]]; then
  printf 'missing .env\n' >&2
  exit 1
fi
set -a
source .env
set +a

"$python_bin" ml_pipeline/spool_enrichment_pages.py \
  --policy-version "$audit_policy" --start-date "$pilot_date" --days 1 \
  --workers "$workers" --retries 5 --timeout 30 \
  --max-rpc-credits "$credit_cap" --execute \
  | tee "$log_dir/paired_fetch_${pilot_date}_${stamp}.jsonl"

"$python_bin" ml_pipeline/import_enrichment_spool.py \
  --policy-version "$audit_policy" --start-date "$pilot_date" --days 1 \
  --workers "${IMPORT_WORKERS:-16}" \
  | tee "$log_dir/paired_import_${pilot_date}_${stamp}.jsonl"

"$python_bin" ml_pipeline/verify_enrichment_decode.py \
  --policy-version "$audit_policy" --start-date "$pilot_date" --days 1 \
  --verify-blobs all \
  | tee "$log_dir/paired_verify_${pilot_date}_${stamp}.json"

"$python_bin" ml_pipeline/compare_paired_enrichment_audit.py \
  --audit-policy "$audit_policy" --selective-policy "$selective_policy" \
  --output "$log_dir/paired_compare_${pilot_date}_${stamp}.json"
