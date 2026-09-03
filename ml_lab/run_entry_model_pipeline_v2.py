#!/usr/bin/env python3
"""Resume-safe orchestrator for the audited Entry Evaluation model build."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path("data/entry_evaluation_model_v1")
STATUS = ROOT / "model_build_status.json"
LOG = ROOT / "model_build.log"
ROBUST = ROOT / "historical/all_runs_2_33/robust_original_first_outcomes/summary.json"
SUMMARY = ROOT / "SUMMARY.md"


def write_status(stage: str, status: str, **extra: object) -> None:
    payload = {
        "stage": stage, "status": status, "pid": os.getpid(),
        "updated_at_utc": datetime.now(timezone.utc).isoformat(), **extra,
    }
    temporary = STATUS.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, sort_keys=True) + "\n")
    os.replace(temporary, STATUS)


def run(stage: str, command: list[str]) -> None:
    write_status(stage, "running", command=command)
    with LOG.open("a") as handle:
        handle.write(f"\n[{datetime.now(timezone.utc).isoformat()}] {stage}: {' '.join(command)}\n")
        handle.flush()
        result = subprocess.run(command, stdout=handle, stderr=subprocess.STDOUT)
    if result.returncode:
        write_status(stage, "failed", returncode=result.returncode)
        raise SystemExit(result.returncode)


def main() -> None:
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    write_status("wait_for_robust_refetch", "running")
    while True:
        if ROBUST.exists():
            payload = json.loads(ROBUST.read_text())
            if payload.get("status") == "complete" and not payload.get("errors"):
                break
            write_status("robust_refetch", "failed", summary=payload)
            raise SystemExit(1)
        time.sleep(10)
    python = sys.executable
    env_prefix = [python]
    run("build_canonical_dataset", env_prefix + ["ml_lab/build_entry_evaluation_dataset_v2.py"])
    run("audit_canonical_dataset", env_prefix + ["ml_lab/audit_entry_evaluation_dataset_v2.py"])
    audit = json.loads((ROOT / "training_v2/data_audit.json").read_text())
    if audit["hard_failures"]:
        write_status("audit_canonical_dataset", "failed", hard_failures=audit["hard_failures"])
        raise SystemExit(1)
    run("train_entry_model", env_prefix + [
        "ml_lab/train_entry_evaluation_model_v2.py", "--replace",
    ])
    report = json.loads((ROOT / "model_v2/report.json").read_text())
    mfe = report["continuous_targets"]["mfe_30m"]["test"]
    activity = report["activity_model"]["test"]
    upside = report["touch_50pct_30m_model"]
    scoped = report["current_live_scope_test"]
    top = report["test_entry_score_top_slices"]
    SUMMARY.write_text(
        "# Entry Evaluation Model v2\n\n"
        f"- Status: {report['status']}\n"
        f"- Rows: {report['rows']}\n"
        f"- Held-out MFE Spearman: {mfe['spearman']}\n"
        f"- Held-out MFE MAE: {mfe['mae']}\n"
        f"- Held-out activity ROC AUC: {activity['roc_auc']}\n"
        f"- Held-out activity average precision: {activity['average_precision']}\n"
        f"- Held-out +50% probability ROC AUC: {upside['test']['roc_auc']}\n"
        f"- Current-gate held-out +50% probability ROC AUC: "
        f"{upside['current_live_scope_test']['roc_auc']}\n"
        f"- Current-gate held-out rows: {scoped['rows']} "
        f"({scoped['regression_rows']} with continuous outcomes)\n"
        f"- Entry-score top slices: `{json.dumps(top, sort_keys=True)}`\n\n"
        "Research only. The upside point regressor did not generalize well; the +50% "
        "event probability showed weak overall and preliminary current-gate ranking. "
        "These metrics are not realized PnL or production approval.\n"
    )
    write_status(
        "complete", "complete", report=str(ROOT / "model_v2/report.json"),
        summary=str(SUMMARY), audit_status=audit["status"], audit_warnings=audit["warnings"],
    )


if __name__ == "__main__":
    main()
