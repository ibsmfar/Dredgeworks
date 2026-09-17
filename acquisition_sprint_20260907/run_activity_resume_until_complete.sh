#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"
set -a
source .env
set +a
root="$repo/acquisition_sprint_20260907"
archive="/Volumes/Seagate Backup Plus Drive/ML"
python="$repo/.venv/bin/python"
start_date="${1:-2026-09-04}"
end_date="${2:-2026-09-06}"
label="${3:-sep04_sep06}"
round=0
while true; do
  incomplete="$(sqlite3 data/ml_universe/universe.sqlite \
    "SELECT COUNT(*) FROM daily_backfills WHERE local_date BETWEEN '$start_date' AND '$end_date' AND activity_status!='complete';")"
  [[ "$incomplete" -gt 0 ]] || break
  round=$((round+1))
  "$python" "$root/retry_command.py" \
    --status "$root/broad_discovery_resume_${label}_status.json" \
    --log "$root/broad_discovery_resume_${label}.log" --stage "activity_resume_${label}_round_${round}" \
    --mount-marker "$archive/.ml_archive_root.json" -- \
    "$python" -u ml_pipeline/backfill_daily.py --start-date "$end_date" \
      --days "$(( ( $(date -j -f '%Y-%m-%d' "$end_date" '+%s') - $(date -j -f '%Y-%m-%d' "$start_date" '+%s') ) / 86400 + 1 ))" \
      --phase activity --workers 16 --resume-deferred --execute
done
