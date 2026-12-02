#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd)"
cd "$project_dir"

if [[ -f "$project_dir/.env" ]]; then
    set -a
    source "$project_dir/.env"
    set +a
fi

exec python3 ml_pipeline/backfill_daily.py "$@"
