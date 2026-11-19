"""Single-owner, restartable materialization queue; never trains or deploys."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def job_fingerprint(job: dict, code_digest: str) -> str:
    digest = hashlib.sha256(json.dumps(job, sort_keys=True).encode())
    digest.update(code_digest.encode())
    for value in job["inputs"]:
        path = Path(value)
        digest.update(str(path).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def ready(job: dict) -> bool:
    return all(Path(value).is_file() for value in job["inputs"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    args.state_dir.mkdir(parents=True, exist_ok=True)
    # OS releases this lock on exit/crash. A second monitor cannot duplicate jobs.
    with (args.state_dir / "owner.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("corpus queue already has an active owner")
        code_digest = hashlib.sha256(b"".join(
            Path(path).read_bytes() for path in plan["code_inputs"]
        )).hexdigest()
        completed_path = args.state_dir / "completed.json"
        completed = json.loads(completed_path.read_text()) if completed_path.exists() else {}
        failed: dict[str, str] = {}
        status = {"pid": os.getpid(), "plan": str(args.plan), "code_sha256": code_digest}

        def publish(**fields):
            status.update(fields)
            status["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
            atomic_json(args.state_dir / "status.json", status)

        try:
            while True:
                if not Path(plan["mount_marker"]).is_file():
                    publish(state="waiting_for_mount", child_pid=None)
                    time.sleep(30)
                    continue
                if shutil.disk_usage(".").free < int(plan["minimum_free_bytes"]):
                    publish(state="waiting_for_disk_space", child_pid=None)
                    time.sleep(30)
                    continue
                pending = []
                for job in plan["jobs"]:
                    if not ready(job):
                        pending.append(job)
                        continue
                    fingerprint = job_fingerprint(job, code_digest)
                    if completed.get(job["id"]) == fingerprint and Path(job["output"]).is_file():
                        continue
                    pending.append(job)
                if not pending:
                    publish(state="materialization_queue_complete", child_pid=None,
                            completed=len(completed), failed=failed)
                    return 0
                candidates = [job for job in pending if ready(job) and job["id"] not in failed]
                if not candidates:
                    publish(state="waiting_for_inputs" if not failed else "needs_triage",
                            child_pid=None, pending=[job["id"] for job in pending], failed=failed)
                    # Failed jobs are not retried in a tight loop; monitor inspects
                    # the traceback and restarts this queue after an actual repair.
                    if failed:
                        return 1
                    time.sleep(30)
                    continue
                job = candidates[0]
                fingerprint = job_fingerprint(job, code_digest)
                log_path = args.state_dir / f"{job['id']}.log"
                command = [sys.executable, "-u", "-m", "rl_trader.historical_materialize", *job["args"]]
                with log_path.open("a") as output:
                    output.write(f"\nSTART {datetime.now(timezone.utc).isoformat()} {fingerprint}\n")
                    output.flush()
                    child = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
                    try:
                        while child.poll() is None:
                            publish(state="materializing", job=job["id"], child_pid=child.pid,
                                    log=str(log_path), log_bytes=log_path.stat().st_size,
                                    completed=len(completed), pending=len(pending))
                            time.sleep(10)
                    except BaseException:
                        child.terminate()
                        try:
                            child.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait()
                        raise
                if child.returncode != 0:
                    failed[job["id"]] = f"exit {child.returncode}; inspect {log_path}"
                    continue
                report = json.loads(Path(job["output"]).read_text())
                if report.get("version") != "historical-rl-materialization-v2-verified-coverage":
                    failed[job["id"]] = "unexpected report version"
                    continue
                completed[job["id"]] = fingerprint
                atomic_json(completed_path, completed)
                publish(state="job_complete", job=job["id"], child_pid=None,
                        terminal=report["terminal_trajectories"], candidates=report["candidates"])
        finally:
            publish(child_pid=None)


if __name__ == "__main__":
    raise SystemExit(main())
