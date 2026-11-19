import json
from pathlib import Path
import tempfile
import unittest

from rl_trader.observed_repair import selected_candidates, repair_profile


class ObservedRepairTests(unittest.TestCase):
    def test_extension_profiles_do_not_overwrite_six_hour_artifacts(self):
        six = repair_profile(6)
        twelve = repair_profile(12)
        self.assertEqual(six, ("rl_observed_extension6h_v1", 21600,
                              "data/rl_coin_agent_v5/observed_market_repaired"))
        self.assertEqual(twelve[1], 43200)
        self.assertNotEqual(six[0], twelve[0])
        self.assertNotEqual(six[2], twelve[2])
        clean = repair_profile(24, "observed-clean")
        self.assertEqual(clean[2], "data/rl_coin_agent_v6/observed_market_repaired24h")
        self.assertNotEqual(clean[2], repair_profile(24)[2])
        with self.assertRaises(ValueError):
            repair_profile(5)

    def test_distinct_cohort_can_use_new_raw_archive_namespace(self):
        profile = repair_profile(6, "observed-clean", "rl_observed_clean_repair_round1_v1")
        self.assertEqual(profile[0], "rl_observed_clean_repair_round1_v1")
        self.assertEqual(profile[1], 21600)
        self.assertNotEqual(profile[0], repair_profile(6)[0])
        separate = repair_profile(12, "observed-clean", "rl_observed_clean_round3_v1",
                                  Path("data/rl_coin_agent_v6/observed_market_round3"))
        self.assertEqual(separate[2], "data/rl_coin_agent_v6/observed_market_round3")
        self.assertNotEqual(separate[2], repair_profile(12, "observed-clean")[2])
        with self.assertRaises(ValueError):
            repair_profile(6, "observed-clean", "../existing")

    def test_repairs_all_incomplete_paths_from_actual_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, report = root / "source.json", root / "report.json"
            source.write_text(json.dumps({"candidates_detail": [
                {"mint": mint, "pool": "pool", "migrated_epoch": 1000,
                 "trigger_epoch": 9000, "trigger_market_cap_usd": 200000,
                 "trigger_buy_share": .55} for mint in ("gap", "long", "done", "decode")]}))
            report.write_text(json.dumps({"contract": "observed-swap-price-flow-v1", "results": [
                {"mint": mint, "activation_epoch": 2000, "status": status}
                for mint, status in (("gap", "missing_market_coverage"), ("long", "needs_extension"),
                                     ("done", "terminal"), ("decode", "source_decode_repair_required"))]}))
            result = selected_candidates(source, [report])
            self.assertEqual([c.mint for c in result], ["gap", "long"])
            self.assertTrue(all(c.trigger_epoch == 2000 for c in result))
            self.assertTrue(all(c.migrated_epoch == 1000 for c in result))
            report.write_text(json.dumps({"contract": "observed-swap-price-flow-v2", "results": [
                {"mint": "gap", "activation_epoch": 15000,
                 "pre_activation_history_complete": False,
                 "status": "missing_market_coverage"}]}))
            self.assertEqual(selected_candidates(source, [report])[0].trigger_epoch, 9000)
            report.write_text(json.dumps({"contract": "unverified", "results": []}))
            with self.assertRaises(ValueError):
                selected_candidates(source, [report])
