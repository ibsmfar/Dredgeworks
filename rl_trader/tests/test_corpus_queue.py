import tempfile
import unittest
from pathlib import Path

from rl_trader.corpus_queue import atomic_json, job_fingerprint, ready


class CorpusQueueTests(unittest.TestCase):
    def test_resume_key_changes_with_source_or_code(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "manifest.json"
            job = {"id": "one", "inputs": [str(source)], "args": []}
            self.assertFalse(ready(job))
            atomic_json(source, {"windows": 1})
            self.assertTrue(ready(job))
            first = job_fingerprint(job, "code-v1")
            self.assertEqual(first, job_fingerprint(job, "code-v1"))
            self.assertNotEqual(first, job_fingerprint(job, "code-v2"))
            atomic_json(source, {"windows": 2})
            self.assertNotEqual(first, job_fingerprint(job, "code-v1"))
            self.assertFalse(source.with_suffix(".json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
