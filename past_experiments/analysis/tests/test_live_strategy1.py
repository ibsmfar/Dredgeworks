import unittest

from killtrenches_analysis.live_strategy1 import (
    ReserveState,
    buy_quantity,
    is_first_buy_for_mint,
    sell_value,
)


class LiveStrategyTests(unittest.TestCase):
    def test_larger_paper_position_has_worse_round_trip(self):
        entry = ReserveState(0, 30.0, 1_000.0, False)
        exit_state = ReserveState(1, 36.0, 1_000.0, False)
        small_stake = 0.1
        large_stake = 1.0
        small = sell_value(buy_quantity(small_stake, entry), exit_state) / small_stake
        large = sell_value(buy_quantity(large_stake, entry), exit_state) / large_stake
        self.assertGreater(small, large)

    def test_buy_and_sell_reverse_at_same_state_except_impact(self):
        state = ReserveState(0, 30.0, 1_000.0, False)
        stake = 0.1
        proceeds = sell_value(buy_quantity(stake, state), state)
        self.assertLess(proceeds, stake)
        self.assertGreater(proceeds, 0)

    def test_duplicate_wallet_buys_are_one_signal_per_mint(self):
        buys = ["same-mint", "same-mint", "other-mint", "same-mint"]
        seen = set()
        signals = [mint for mint in buys if is_first_buy_for_mint(mint, seen)]
        self.assertEqual(signals, ["same-mint", "other-mint"])


if __name__ == "__main__":
    unittest.main()
