import unittest

from rl_trader.execution import (
    constant_product_buy_for_tokens,
    constant_product_buy_with_quote,
    constant_product_sell_tokens,
)


class ExecutionFeeTests(unittest.TestCase):
    def test_pumpswap_quote_leg_fees(self):
        # Independent arithmetic reference to Pump's SDK buyBaseInput and
        # sellBaseInput, ignoring atomic-unit rounding in this dollar simulator.
        buy = constant_product_buy_for_tokens(100, 1000, 2000, fee_fraction=.01)
        self.assertAlmostEqual(buy.input_amount, (2000 * 100 / 900) * 1.01)
        inverse = constant_product_buy_with_quote(buy.input_amount, 1000, 2000, fee_fraction=.01)
        self.assertAlmostEqual(inverse.output_amount, 100)
        sell = constant_product_sell_tokens(100, 1000, 2000, fee_fraction=.01)
        self.assertAlmostEqual(sell.output_amount, (2000 * 100 / 1100) * .99)

    def test_rejects_invalid_fees(self):
        for function in (constant_product_buy_for_tokens, constant_product_buy_with_quote,
                         constant_product_sell_tokens):
            for fee in (-.1, 1, float('nan')):
                self.assertIsNone(function(10, 1000, 2000, fee_fraction=fee))
