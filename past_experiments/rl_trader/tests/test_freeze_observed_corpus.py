import unittest
from rl_trader.freeze_observed_corpus import resolve_population


def report(status, mint="a", contract="observed-swap-price-flow-v2"):
    return {"contract": contract, "results": [{"mint": mint, "status": status}]}


class FreezeObservedTests(unittest.TestCase):
    def test_complete_repair_replaces_gap_without_dropping_no_gate(self):
        result = resolve_population([report("missing_market_coverage"),
                                     report("no_observed_gate_activation", "b"), report("terminal")])
        self.assertEqual(result["a"]["status"], "terminal")
        self.assertEqual(result["b"]["status"], "no_observed_gate_activation")

    def test_rejects_unresolved_duplicate_and_old_schema(self):
        for reports in ([report("needs_extension")],
                        [report("terminal"), report("terminal")],
                        [report("terminal"), report("missing_market_coverage")],
                        [report("terminal", contract="observed-swap-price-flow-v1")]):
            with self.assertRaises(ValueError):
                resolve_population(reports)
