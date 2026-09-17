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
status="$root/broad_queue_status.json"

stage() {
  local name="$1" log="$2"
  shift 2
  "$python" "$root/retry_command.py" --status "$status" --log "$log" \
    --stage "$name" --mount-marker "$archive/.ml_archive_root.json" -- "$@"
}

stage discover_sep04_sep06 "$root/broad_discovery_sep04_sep06.log" \
  "$python" -u ml_pipeline/backfill_daily.py --start-date 2026-09-06 --days 3 \
  --workers 16 --resume-deferred --execute
stage fetch_sep04_sep06 "$root/broad_fetch_sep04_sep06.log" \
  "$python" -u ml_pipeline/run_recent_rl_enrichment.py --start-date 2026-09-06 \
  --days 3 --workers 16 --archive-root "$archive" \
  --state-dir "$root/broad_recent_sep04_sep06"

# September 7 is fetched only after its America/Toronto calendar day closes.
target_epoch="$(TZ=America/Toronto date -j -f '%Y-%m-%d %H:%M:%S' '2026-09-08 00:10:00' '+%s')"
while [[ "$(date '+%s')" -lt "$target_epoch" ]]; do
  "$python" - "$status" <<'PY'
import json,sys
from datetime import datetime,timezone
from pathlib import Path
p=Path(sys.argv[1]); v=json.loads(p.read_text()) if p.exists() else {}
v.update(state="waiting_for_sep07_close",stage="sep07",child_pid=None,
         updated_at_utc=datetime.now(timezone.utc).isoformat())
t=p.with_suffix('.json.tmp'); t.write_text(json.dumps(v,indent=2,sort_keys=True)+'\n'); t.replace(p)
PY
  sleep 60
done
stage discover_sep07 "$root/broad_discovery_sep07.log" \
  "$python" -u ml_pipeline/backfill_daily.py --start-date 2026-09-07 --days 1 \
  --workers 16 --resume-deferred --execute
stage fetch_sep07 "$root/broad_fetch_sep07.log" \
  "$python" -u ml_pipeline/run_recent_rl_enrichment.py --start-date 2026-09-07 \
  --days 1 --workers 16 --archive-root "$archive" \
  --state-dir "$root/broad_recent_sep07"
