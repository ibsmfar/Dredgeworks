#!/usr/bin/env python3
"""Refresh aggregate progress for the frozen continuous-first-12h queue."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(__file__).resolve().parent / "continuous_first12h"
ARCHIVE = Path("/Volumes/Seagate Backup Plus Drive/ML")
DB = ROOT / "data/ml_universe/universe.sqlite"

def main() -> None:
    plan = json.loads((STATE / "parts.json").read_text())
    rows=[]
    for part in plan["parts"]:
        policy=part["policy_version"]; day=part["cohort_local_date"]
        manifest=ARCHIVE/"raw_day_shards"/policy/day/"archive.manifest.json"
        local=STATE/"staging"/"raw_day_shards"/policy/f"{day}.checkpoint.json"
        job=STATE/"jobs"/policy/"job.json"
        state="pending"; details={}
        if manifest.is_file():
            value=json.loads(manifest.read_text()); state="complete" if value.get("status")=="complete" else "partial"
            details={key:value.get(key) for key in ("pages","transactions","verified_at_utc")}
            details["bytes"]=(value.get("shard") or {}).get("bytes")
        elif local.is_file(): state="partial"
        elif job.is_file():
            value=json.loads(job.read_text()); state="partial" if value.get("status") in {"fetching","partial","interrupted"} else "pending"
        rows.append({**part,"state":state,**details})
    policy_state={row["policy_version"]:row["state"] for row in rows}
    policies=list(policy_state)
    placeholders=",".join("?" for _ in policies)
    connection=sqlite3.connect(DB)
    membership=connection.execute(
      f"SELECT w.mint,g.migrated_epoch,w.policy_version FROM enrichment_windows w "
      f"JOIN graduated_mints g ON g.mint=w.mint WHERE w.policy_version IN ({placeholders}) "
      f"GROUP BY w.mint,w.policy_version", policies).fetchall()
    connection.close()
    mint_policies={}
    mint_epoch={}
    for mint,epoch,policy in membership:
      mint_policies.setdefault(mint,set()).add(policy); mint_epoch[mint]=int(epoch)
    cohort_progress={}
    mint_counts={"complete":0,"partial":0,"pending":0}
    zone=ZoneInfo("America/Toronto")
    for mint,required in mint_policies.items():
      states={policy_state[p] for p in required}
      state="complete" if states=={"complete"} else ("partial" if states & {"complete","partial"} else "pending")
      mint_counts[state]+=1
      cohort=datetime.fromtimestamp(mint_epoch[mint],zone).date().isoformat()
      row=cohort_progress.setdefault(cohort,{"frozen":0,"complete":0,"partial":0,"pending":0})
      row["frozen"]+=1; row[state]+=1
    summary={
      "version":"continuous-first12h-progress-v1","updated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mints_frozen":json.loads((STATE/"plan.json").read_text())["mints"],
      "parts_total":len(rows),"parts_complete":sum(r["state"]=="complete" for r in rows),
      "parts_partial":sum(r["state"]=="partial" for r in rows),
      "parts_pending":sum(r["state"]=="pending" for r in rows),
      "mints_fully_covered":mint_counts["complete"],
      "mints_in_partial_parts":mint_counts["partial"],
      "mints_pending":mint_counts["pending"],
      "cohort_progress":dict(sorted(cohort_progress.items())),
      "verified_pages":sum(int(r.get("pages") or 0) for r in rows),
      "verified_transactions":sum(int(r.get("transactions") or 0) for r in rows),
      "verified_bytes":sum(int(r.get("bytes") or 0) for r in rows),"parts":rows}
    temporary=(STATE/"progress.json.tmp"); temporary.write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n"); temporary.replace(STATE/"progress.json")
    print(json.dumps({key:summary[key] for key in ("mints_frozen","mints_fully_covered","mints_in_partial_parts","mints_pending","parts_total","parts_complete","parts_partial","parts_pending","verified_transactions")},sort_keys=True))
if __name__ == "__main__": main()
