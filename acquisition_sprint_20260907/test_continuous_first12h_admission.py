from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import check_continuous_first12h_admission as admission


class ClaimOwnerStateTests(unittest.TestCase):
    def owner_file(self, value: str = "123\n"):
        temporary = tempfile.TemporaryDirectory()
        path = Path(temporary.name) / "owner.pid"
        path.write_text(value)
        return temporary, path

    def test_stopped_owner_is_not_runnable(self) -> None:
        temporary, path = self.owner_file()
        self.addCleanup(temporary.cleanup)
        with patch.object(admission, "pid_is_live", return_value=True), patch.object(
            admission.subprocess,
            "run",
            return_value=SimpleNamespace(stdout="Ts+\n"),
        ):
            self.assertFalse(admission.pid_is_runnable(path))

    def test_sleeping_owner_remains_runnable(self) -> None:
        temporary, path = self.owner_file()
        self.addCleanup(temporary.cleanup)
        with patch.object(admission, "pid_is_live", return_value=True), patch.object(
            admission.subprocess,
            "run",
            return_value=SimpleNamespace(stdout="Ss+\n"),
        ):
            self.assertTrue(admission.pid_is_runnable(path))

    def test_uninspectable_live_owner_is_retained_conservatively(self) -> None:
        temporary, path = self.owner_file()
        self.addCleanup(temporary.cleanup)
        with patch.object(admission, "pid_is_live", return_value=True), patch.object(
            admission.subprocess, "run", side_effect=FileNotFoundError
        ):
            self.assertTrue(admission.pid_is_runnable(path))


if __name__ == "__main__":
    unittest.main()
