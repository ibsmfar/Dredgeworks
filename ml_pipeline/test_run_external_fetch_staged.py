from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "ml_pipeline" / "run_external_fetch_staged.sh"
REAL_PYTHON = REPO / ".venv" / "bin" / "python"


class StagedFetchRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(tempfile.mkdtemp(prefix="staged-fetch-runner-"))
        self.archive = self.temp / "archive"
        self.archive.mkdir()
        (self.archive / ".ml_archive_root.json").write_text("{}\n")
        self.jobs = self.temp / "jobs"
        self.scratch = self.temp / "scratch"
        self.fake_python = self.temp / "fake-python"
        self.fake_python.write_text(
            "#!/bin/zsh\n"
            f'if [[ "$1" == "-" ]]; then exec {REAL_PYTHON} "$@"; fi\n'
            'if [[ "$1" == "ml_pipeline/plan_enrichment_windows.py" ]]; then\n'
            "  print '{\"planned\":true}'\n"
            "  exit 0\n"
            "fi\n"
            'if [[ "$1" == "ml_pipeline/spool_enrichment_sharded.py" ]]; then\n'
            '  if [[ -n "${FAKE_FETCH_SLEEP:-}" ]]; then exec sleep "$FAKE_FETCH_SLEEP"; fi\n'
            "  exit 0\n"
            "fi\n"
            'if [[ "$1" == "ml_pipeline/archive_day_shard.py" ]]; then\n'
            '  for arg in "$@"; do [[ "$arg" == "--verify-existing" ]] && exit 2; done\n'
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
            "SCRATCH_ROOT": str(self.scratch),
            "ALLOW_NON_APFS_SCRATCH": "1",
            "JOB_ROOT": str(self.jobs),
            "JOB_NAME": name,
            "NEWEST_DATE": "2026-08-03",
            "DAYS": "1",
            "CONCURRENT_DAYS": "1",
            "WORKERS_PER_DAY": "1",
            "COMPRESSION_WORKERS_PER_DAY": "1",
        }

    def test_completes_fetch_then_archive(self) -> None:
        result = subprocess.run(
            [str(RUNNER)],
            cwd=REPO,
            env=self.environment("complete"),
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((self.jobs / "complete" / "job.json").read_text())
        self.assertEqual(manifest["status"], "complete")
        self.assertEqual(manifest["archive_format"], "helius-day-archive-v1")

    def test_interrupt_is_fast_and_restartable(self) -> None:
        env = self.environment("interrupt")
        env["FAKE_FETCH_SLEEP"] = "30"
        process = subprocess.Popen(
            [str(RUNNER)],
            cwd=REPO,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        job = self.jobs / "interrupt"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            path = job / "job.json"
            if (
                path.exists()
                and json.loads(path.read_text()).get("status") == "fetching"
            ):
                break
            time.sleep(0.02)
        else:
            self.fail("runner never entered fetching")
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        _stdout, stderr = process.communicate(timeout=5)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(process.returncode, 130, stderr)
        self.assertEqual(
            json.loads((job / "job.json").read_text())["status"], "interrupted"
        )
        self.assertFalse((job / ".running").exists())

        restarted = subprocess.run(
            [str(RUNNER)],
            cwd=REPO,
            env=self.environment("interrupt"),
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertEqual(
            json.loads((job / "job.json").read_text())["status"], "complete"
        )


if __name__ == "__main__":
    unittest.main()
