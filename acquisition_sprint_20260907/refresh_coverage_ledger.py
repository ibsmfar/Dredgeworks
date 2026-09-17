#!/usr/bin/env python3
"""Refresh the sprint's small, targeted coverage and storage ledger."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
STATE = Path(__file__).resolve().parent
ARCHIVE = Path("/Volumes/Seagate Backup Plus Drive/ML")
DB = ROOT / "data/ml_universe/universe.sqlite"
POLICIES = {
    "rl_curve_source_v1": (date(2026, 8, 25), date(2026, 9, 7)),
    "acq_s4_jupiter_continuous_24h_v1": (date(2026, 8, 13), date(2026, 8, 26)),
}


def days(lower: date, upper: date):
    current = lower
    while current <= upper:
        yield current
        current += timedelta(days=1)


def manifest(policy: str, value: date) -> dict:
    path = ARCHIVE / "raw_day_shards" / policy / str(value) / "archive.manifest.json"
    if not path.is_file():
        return {"date": str(value), "state": "not_archived"}
    payload = json.loads(path.read_text())
    return {
        "date": str(value), "state": payload.get("status"),
        "windows": payload.get("windows"), "pages": payload.get("pages"),
        "transactions": payload.get("transactions"),
        "estimated_rpc_credits": (payload.get("pages") or 0) * 50,
        "bytes": (payload.get("shard") or {}).get("bytes"),
        "payload_projection": payload.get("payload_projection"),
        "verified_at_utc": payload.get("verified_at_utc"),
    }


def main() -> None:
    with sqlite3.connect(DB) as connection:
        connection.row_factory = sqlite3.Row
        scans = {}
        for policy in POLICIES:
            scans[policy] = [dict(row) for row in connection.execute(
                "SELECT s.status,COUNT(*) AS windows,SUM(s.pages) AS pages,"
                "SUM(s.transactions_fetched) AS transactions,SUM(s.rpc_credits) AS estimated_rpc_credits "
                "FROM enrichment_window_scans s JOIN enrichment_windows w ON w.id=s.window_id "
                "WHERE w.policy_version=? GROUP BY s.status ORDER BY s.status", (policy,))]
        discovery = [dict(row) for row in connection.execute(
            "SELECT local_date,migration_status,migrations_found,activity_status,"
            "activity_pools_complete,activity_pages,activity_rpc_credits,last_error,updated_at_utc "
            "FROM daily_backfills WHERE local_date BETWEEN '2026-09-04' AND '2026-09-07' "
            "ORDER BY local_date")]
    archives = {policy: [manifest(policy, value) for value in days(*bounds)]
                for policy, bounds in POLICIES.items()}
    internal = shutil.disk_usage(ROOT)
    external = shutil.disk_usage(ARCHIVE)
    payload = {
        "version": "helius-acquisition-coverage-ledger-v1",
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_intervals": {
            "candidate": "graduation to 24h after first retained Jupiter/Strategy4 observation",
            "broad": "local calendar days 2026-09-04 through 2026-09-07",
        },
        "existing_scope_note": "Aug 4-23 are completed requested windows, not lifetime-complete histories.",
        "account_credit_snapshot": {
            "kind": "user_reported_not_live_verified", "used": 34_000_000,
            "included": 100_000_000,
            "policy": "continue until queues complete or actual Helius credit-exhaustion response",
        },
        "archives": archives, "window_scan_status": scans,
        "recent_discovery": discovery,
        "storage": {
            "internal_free_bytes": internal.free,
            "external_free_bytes": external.free,
            "external_marker_present": (ARCHIVE / ".ml_archive_root.json").is_file(),
        },
        "sol_usd": {"readings_per_day": 3, "spacing_hours": 8,
                    "file": str(STATE / "sol_usd_samples.csv"),
                    "approximate": True, "causal_preceding_sample": True},
        "notes": [
            "Archive complete means exhausted pagination plus HSP3 and external checksum verification.",
            "RPC credits in this ledger are code estimates unless explicitly labeled account-observed.",
            "Failures and inactive/empty windows remain represented in database scan status and manifests.",
        ],
    }
    output = STATE / "coverage_ledger.json"
    temporary = output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(output)
    print(json.dumps({"output": str(output), "policies": list(POLICIES)}, sort_keys=True))


if __name__ == "__main__":
    main()
