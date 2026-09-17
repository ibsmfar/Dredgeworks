import unittest
import json
from pathlib import Path
import tempfile
import numpy as np

from rl_trader.corpus_audit import audit, check_trajectory
from rl_trader.synthetic import synthetic_trajectory


class CorpusAuditTests(unittest.TestCase):
    def test_extended_report_resolves_old_pending_without_counting_coin_twice(self):
        class EmptyStore:
            def __init__(self, root):
                self.root = root
            def ids(self):
                return []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, horizon, status in [
                ("original.json", 3600, "needs_extension"),
                ("extension.json", 10800, "terminal"),
            ]:
                (root / name).write_text(json.dumps({
                    "version": "historical-rl-materialization-v2-verified-coverage",
                    "stored_campaign_ids": [], "candidates": 1,
                    "horizon_seconds": horizon,
                    "results": [{"mint": "coin", "status": status}],
                }))
            result = audit(EmptyStore(root / "market"), root)
            self.assertEqual(result["reported_candidates"], 1)
            self.assertEqual(result["materialization_attempts"], 2)
            self.assertEqual(result["materialization_statuses"], {"terminal": 1})
            self.assertEqual(len(result["retried_candidates"]["coin"]), 2)
            self.assertFalse(result["errors"])
            report = root / "extension.json"
            content = json.loads(report.read_text())
            content["horizon_seconds"] = 1800
            report.write_text(json.dumps(content))
            self.assertIn("regressed", audit(EmptyStore(root / "market"), root)["errors"]["coin"])

    def test_rejects_stale_quote_after_drain(self):
        trajectory = synthetic_trajectory("audit", seconds=60)
        trajectory.token_reserves = trajectory.token_reserves.astype(np.float64)
        trajectory.quote_reserves_usd = trajectory.quote_reserves_usd.astype(np.float64)
        trajectory.mark_prices_usd = trajectory.mark_prices_usd.astype(np.float64)
        trajectory.token_reserves[:] = 1000
        trajectory.quote_reserves_usd[:] = trajectory.mark_prices_usd * 1000
        trajectory.buy_prices_usd = trajectory.mark_prices_usd * 1.01
        trajectory.sell_prices_usd = trajectory.mark_prices_usd * .99
        check_trajectory(trajectory)
        trajectory.token_reserves[-1] = 0
        trajectory.quote_reserves_usd[-1] = 0
        with self.assertRaisesRegex(ValueError, "executability disagrees"):
            check_trajectory(trajectory)
        trajectory.executable_buy[-1] = False
        trajectory.executable_sell[-1] = False
        with self.assertRaisesRegex(ValueError, "mark disagrees"):
            check_trajectory(trajectory)
        trajectory.mark_prices_usd[-1] = 0
        trajectory.buy_prices_usd[-1] = 0
        trajectory.sell_prices_usd[-1] = 0
        check_trajectory(trajectory)
        trajectory.token_reserves[-1] = np.nan
        with self.assertRaisesRegex(ValueError, "non-finite pool"):
            check_trajectory(trajectory)


if __name__ == "__main__":
    unittest.main()
