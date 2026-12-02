"""Offline contracts for infrastructure shared by historical strategies."""

import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from core.decoding import pumpswap
from core.util import base58

ROOT = Path(__file__).resolve().parents[1]


class SharedTransactionTests(unittest.TestCase):
    def test_codec_roundtrip_and_invalid_alphabet(self):
        for raw in (b"", b"\0", bytes(32), bytes(range(256)), b"\0\0\xff"):
            self.assertEqual(base58.b58decode(base58.b58encode(raw)), raw)
        for bad in ("0", "O", "I", "l", " "):
            with self.assertRaises(ValueError):
                base58.b58decode(bad)

    def test_historical_schema_boundary_remains_explicit(self):
        from rl_trader import pumpswap_events as old
        from zeta.execution import pump_events as new

        rows = json.loads(
            (
                ROOT / "zeta/execution/tests/fixtures/deployed_swap_events.json"
            ).read_text()
        )
        for row in rows:
            raw = base64.b64decode(row["payload_base64"])
            self.assertIn("pool_creator_fees", new.decode_event(raw))
            with self.assertRaisesRegex(ValueError, "unknown.*suffix"):
                old.decode_event(raw)
            tx = {
                "meta": {
                    "innerInstructions": [
                        {
                            "instructions": [
                                {
                                    "programId": pumpswap.PROGRAM,
                                    "data": base58.b58encode(
                                        pumpswap.EVENT_CPI_PREFIX + raw
                                    ),
                                }
                            ]
                        }
                    ]
                }
            }
            self.assertEqual(new.transaction_events(tx), [new.decode_event(raw)])
            with self.assertRaises(ValueError):
                old.transaction_events(tx)

    def test_partial_fields_and_invalid_bool_still_fail(self):
        prefix = hashlib.sha256(b"event:InitBoostEvent").digest()[:8]
        self.assertEqual(pumpswap.decode_event(prefix), {"event": "InitBoostEvent"})
        with self.assertRaisesRegex(ValueError, "truncated"):
            pumpswap.decode_event(prefix + b"\0")
        self.assertIsNone(pumpswap.decode_event(b"unknown!"))

    def test_execution_import_has_no_research_or_provider_dependencies(self):
        script = """
import sys
import zeta.execution.pump_events
assert not any(name == 'alpha' or name.startswith(('alpha.', 'rl_trader.', 'ml_pipeline.', 'torch', 'lightgbm', 'sklearn', 'numpy')) for name in sys.modules)
"""
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                f"import sys; sys.path.insert(0, {str(ROOT)!r});" + script,
            ],
            check=True,
            cwd="/tmp",
        )

    def test_bare_pipeline_import_works_without_repository_on_pythonpath(self):
        script = """
import sys
sys.path[:] = [p for p in sys.path if p != REPO]
sys.path.insert(0, PIPELINE)
from reference_market import CompletedCandle, CausalReferenceSeries
from probe_pump_migrations_helius import b58encode
assert CausalReferenceSeries([CompletedCandle(0, 60, 1.)]).at_or_before(60) == 1.
assert b58encode(bytes(2)) == '11'
"""
        script = (
            f"REPO={str(ROOT)!r}; PIPELINE={str(ROOT / 'tools/acquisition')!r}\n" + script
        )
        subprocess.run([sys.executable, "-I", "-c", script], check=True, cwd="/tmp")


class SharedResearchTests(unittest.TestCase):
    def test_equal_coin_and_active_quiet_mass(self):
        import numpy as np
        from core.ml.barrier_metrics import weights

        d = {"ids": np.array([0, 0, 0, 1, 1]), "k": np.array([0, 0, 1, 0, 0])}
        np.testing.assert_allclose(weights(d), [0.4, 0.4, 0.2, 0.5, 0.5])
        np.testing.assert_allclose(weights(d, 0), [0.5, 0.5, 0.0, 0.5, 0.5])

    def test_first_touch_matches_ordered_future_scan(self):
        import numpy as np
        from core.ml.barrier_labels import first_touch

        rng = np.random.default_rng(91)
        age = np.cumsum(rng.integers(0, 15, 150))
        price = np.cumsum(rng.normal(0, 0.08, len(age)))
        duration = int(age[-1] + 601)
        labels, touched = first_touch(age, price, duration, lower=0.1)
        for i in range(len(age)):
            hit = next(
                (
                    j
                    for j in range(i + 1, len(age))
                    if age[j] <= age[i] + 300
                    and (
                        price[j] >= price[i] + np.log1p(0.2)
                        or price[j] <= price[i] + np.log1p(-0.1)
                    )
                ),
                -1,
            )
            self.assertEqual(touched[i], hit)
            self.assertEqual(
                labels[i],
                0 if hit < 0 else (1 if price[hit] >= price[i] + np.log1p(0.2) else -1),
            )

    def test_legacy_reference_pickle_remains_loadable(self):
        import pickle
        from reference_market import CompletedCandle

        # Protocol-0 object referring to the historical bare module name.
        original = b"ccopy_reg\n_reconstructor\np0\n(creference_market\nCompletedCandle\np1\nc__builtin__\nobject\np2\nNtp3\nRp4\n(dp5\nVstart_epoch\np6\nI0\nsVseconds\np7\nI60\nsVclose_usd\np8\nF100.0\nsb."
        value = pickle.loads(original)
        self.assertIsInstance(value, CompletedCandle)
        self.assertEqual(value.known_epoch, 60)


if __name__ == "__main__":
    unittest.main()
