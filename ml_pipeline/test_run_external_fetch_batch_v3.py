import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "ml_pipeline" / "run_external_fetch_batch_v3.sh"
REAL_PYTHON = REPO / ".venv" / "bin" / "python"


class ExternalFetchBatchV3RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(tempfile.mkdtemp(prefix="fetch-v3-runner-"))
        self.archive = self.temp / "archive"
        self.archive.mkdir()
        (self.archive / ".ml_archive_root.json").write_text("{}\n")
        self.jobs = self.temp / "jobs"
        self.fake_python = self.temp / "fake-python"
        self.fake_python.write_text(
            "#!/bin/zsh\n"
            f"if [[ \"$1\" == \"-\" ]]; then exec {REAL_PYTHON} \"$@\"; fi\n"
            "if [[ \"$1\" == \"ml_pipeline/plan_enrichment_windows.py\" ]]; then\n"
            "  if [[ -n \"${FAKE_PLAN_SLEEP:-}\" ]]; then exec sleep \"$FAKE_PLAN_SLEEP\"; fi\n"
            "  print '{\"planned\":true}'\n"
            "  exit 0\n"
            "fi\n"
            "if [[ \"$1\" == \"ml_pipeline/spool_enrichment_sharded.py\" ]]; then\n"
            "  if [[ -n \"${FAKE_FETCH_SLEEP:-}\" ]]; then exec sleep \"$FAKE_FETCH_SLEEP\"; fi\n"
            "  exit 0\n"
            "fi\n"
            "exit 99\n"
        )
        self.fake_python.chmod(0o755)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp)

    def environment(self, name: str) -> dict[str, str]:
        return {
            **os.environ,
            "PYTHON_BIN": str(self.fake_python),
            "ARCHIVE_ROOT": str(self.archive),
            "SPOOL_DIR": str(self.archive / "spool"),
            "JOB_ROOT": str(self.jobs),
            "JOB_NAME": name,
            "NEWEST_DATE": "2026-08-13",
            "DAYS": "1",
            "CONCURRENT_DAYS": "1",
            "WORKERS_PER_DAY": "1",
            "COMPRESSION_WORKERS_PER_DAY": "1",
        }

    def test_preserves_stale_lock_and_completes(self) -> None:
        job = self.jobs / "stale-lock"
        lock = job / ".running"
        lock.mkdir(parents=True)
        (lock / "owner.pid").write_text("99999999\n")
        result = subprocess.run(
            [str(RUNNER)], cwd=REPO, env=self.environment("stale-lock"),
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((job / "job.json").read_text())
        self.assertEqual(manifest["status"], "complete")
        self.assertEqual(json.loads((job / "plan.json").read_text()), {"planned": True})
        self.assertFalse(lock.exists())
        self.assertEqual(len(list(job.glob(".running.stale.*.99999999"))), 1)

    def test_interrupts_planner_cleanly_then_restarts(self) -> None:
        name = "interrupt-planner"
        env = self.environment(name)
        env["FAKE_PLAN_SLEEP"] = "30"
        process = subprocess.Popen(
            [str(RUNNER)], cwd=REPO, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        job = self.jobs / name
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (job / ".running" / "owner.pid").exists():
                break
            time.sleep(0.02)
        else:
            self.fail("runner never acquired its lock")
        process.send_signal(signal.SIGTERM)
        _stdout, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 130, stderr)
        self.assertEqual(json.loads((job / "job.json").read_text())["status"], "interrupted")
        self.assertFalse((job / ".running").exists())
        self.assertFalse((job / "plan.json").exists())

        restarted = subprocess.run(
            [str(RUNNER)], cwd=REPO, env=self.environment(name),
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertEqual(json.loads((job / "job.json").read_text())["status"], "complete")

    def test_interrupts_active_fetch_cleanly_then_restarts(self) -> None:
        name = "interrupt-fetch"
        env = self.environment(name)
        env["FAKE_FETCH_SLEEP"] = "30"
        process = subprocess.Popen(
            [str(RUNNER)], cwd=REPO, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        job = self.jobs / name
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            manifest_path = job / "job.json"
            if manifest_path.exists():
                manifest = json.loads(manifest_path.read_text())
                if manifest.get("status") == "fetching":
                    break
            time.sleep(0.02)
        else:
            self.fail("runner never entered fetching state")
        process.send_signal(signal.SIGTERM)
        _stdout, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 130, stderr)
        self.assertEqual(json.loads((job / "job.json").read_text())["status"], "interrupted")
        self.assertFalse((job / ".running").exists())

        restarted = subprocess.run(
            [str(RUNNER)], cwd=REPO, env=self.environment(name),
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertEqual(json.loads((job / "job.json").read_text())["status"], "complete")


if __name__ == "__main__":
    unittest.main()
