import json, unittest
from zeta.execution.diagnostics import FeedError, diagnostic
from zeta.execution.shadow import Book


class DiagnosticTests(unittest.TestCase):
    def test_payload_and_locals_never_logged_but_location_preserved(self):
        secret = "https://provider/?api-key=SECRET"
        try:
            try:
                raise ValueError(secret)
            except ValueError as exc:
                raise FeedError(
                    "transport failed",
                    http_status=429,
                    close_code=1006,
                    provider_code=-32005,
                ) from exc
        except Exception as exc:
            d = diagnostic(exc)
        text = json.dumps(d)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("https:", text)
        self.assertEqual(d["exception_chain"][0]["http_status"], 429)
        self.assertEqual(d["exception_chain"][1]["type"], "ValueError")
        self.assertTrue(d["exception_chain"][1]["frames"])

    def test_gap_flag_does_not_permanently_block_eligible_resumption(self):
        b = Book(5, 100, 1000, {"buy": [1], "sell": [1], "build_seconds": 0.4})
        signal = {"signal": "a", "at": 1, "mint": "m", "pool": "p", "fx": 100}
        b.s.update(valid=False, entries_paused=True, coverage_gaps=1)
        b.signal(signal, 1)
        self.assertEqual(len(b.active()), 0)
        b.s["entries_paused"] = False
        b.signal(signal, 1)
        self.assertEqual(len(b.active()), 1)
        self.assertFalse(b.s["valid"])

    def test_integrity_failure_cannot_resume_entries(self):
        b = Book(5, 100, 1000, {"buy": [1], "sell": [1], "build_seconds": 0.4})
        b.s.update(valid=False, halted=True, entries_paused=False)
        b.signal({"signal": "a", "at": 1, "mint": "m", "pool": "p", "fx": 100}, 1)
        self.assertFalse(b.active())
