import json, tempfile, unittest
from pathlib import Path
from zeta.execution.replay_tape import ReplayTape


class TapeTests(unittest.TestCase):
    def test_bounded_and_explicitly_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            tape = ReplayTape(folder, 100)
            tape.record("tick", 1, {"fx": 100})
            tape.record("snapshots", 2, {"large": "x" * 200})
            tape.record("tick", 3, {})
            rows = tape.path.read_text().splitlines()
            self.assertEqual(len(rows), 1)
            self.assertEqual(json.loads(rows[0])["at"], 1)
            self.assertTrue(tape.stopped)
            self.assertTrue((Path(folder) / "REPLAY_INCOMPLETE.json").exists())
