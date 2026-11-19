import base64
import hashlib
import unittest
from unittest.mock import patch

from decode_enrichment_windows import WSOL_MINT
from probe_pump_migrations_helius import b58decode, b58encode
from rl_trader.curve_decode import decode_curve_transaction
from rl_trader.pumpswap_events import EVENT_CPI_PREFIX, PROGRAM
from rl_trader.tests.test_pumpswap_events import BUY

POOL = "6t3zyJct5o5p4pnLWc2HbMz34NP21a5KVx3KQUgdPKJW"


def transaction():
    def balance(index, mint, raw, decimals):
        return {"accountIndex": index, "mint": mint, "owner": POOL,
                "uiTokenAmount": {"amount": str(raw), "decimals": decimals}}
    return {
        "blockTime": 1787544070, "slot": 441310798,
        "transaction": {"signatures": ["fixture"], "message": {
            "accountKeys": ["base-vault", "quote-vault", POOL],
            "header": {"numRequiredSignatures": 0}}},
        "meta": {"err": None,
            "preTokenBalances": [balance(0, "mint", 206900000000000, 6),
                                 balance(1, WSOL_MINT, 67405853768, 9)],
            "postTokenBalances": [balance(0, "mint", 204523697136743, 6),
                                  balance(1, WSOL_MINT, 68393530155, 9)],
            "innerInstructions": [{"instructions": [{"programId": PROGRAM,
                "data": b58encode(EVENT_CPI_PREFIX + base64.b64decode(BUY))}]}],
        },
    }


class CurveDecodeTests(unittest.TestCase):
    def test_withdrawal_updates_reserves_without_trade_volume(self):
        tx = transaction()
        raw = (hashlib.sha256(b"event:WithdrawEvent").digest()[:8]
               + (1787544070).to_bytes(8, "little") + (1).to_bytes(8, "little") * 10
               + b58decode(POOL) + bytes(32 * 4))
        tx["meta"]["innerInstructions"][0]["instructions"][0]["data"] = b58encode(EVENT_CPI_PREFIX + raw)
        result = decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1.)
        self.assertEqual(result.swaps, ())
        self.assertAlmostEqual(result.real_quote_reserve_usd, 68.393530155)

    def test_pool_creation_is_not_swap_and_does_not_hide_following_buy(self):
        tx = transaction()
        raw = (hashlib.sha256(b"event:CreatePoolEvent").digest()[:8]
               + (1787544070).to_bytes(8, "little") + bytes(2 + 96)
               + bytes([6, 9]) + (1).to_bytes(8, "little") * 7
               + bytes(1) + b58decode(POOL) + bytes(32 * 4) + bytes(1))
        instructions = tx["meta"]["innerInstructions"][0]["instructions"]
        buy = instructions.pop()
        instructions.append({"programId": PROGRAM, "data": b58encode(EVENT_CPI_PREFIX + raw)})
        result = decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1.)
        self.assertEqual(result.swaps, ())
        instructions.append(buy)
        result = decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1.)
        self.assertEqual(len(result.swaps), 1)
        self.assertEqual(result.swaps[0].side, "buy")

    def test_authenticated_deposit_is_liquidity_not_trade_flow(self):
        tx = transaction()
        raw = (hashlib.sha256(b"event:DepositEvent").digest()[:8]
               + (1787544070).to_bytes(8, "little") + (1).to_bytes(8, "little") * 10
               + b58decode(POOL) + bytes(32 * 4))
        tx["meta"]["innerInstructions"][0]["instructions"][0]["data"] = b58encode(EVENT_CPI_PREFIX + raw)
        result = decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1., retain_unpriced_flow=True)
        self.assertEqual(result.swaps, ())
        self.assertGreater(result.real_quote_reserve_usd, 0)

    def test_observed_quality_keeps_zero_quote_flow_without_inventing_price(self):
        event = {"event": "SellEvent", "pool": POOL, "user": "seller",
                 "base_amount_in": 702, "quote_amount_out": 0}
        with patch("rl_trader.curve_decode.transaction_events", return_value=[event]):
            with self.assertRaisesRegex(ValueError, "nonpositive"):
                decode_curve_transaction(transaction(), "mint", POOL, WSOL_MINT, 1.)
            result = decode_curve_transaction(transaction(), "mint", POOL, WSOL_MINT, 1.,
                                              retain_unpriced_flow=True)
        self.assertEqual(len(result.swaps), 1)
        self.assertGreater(result.swaps[0].token_amount, 0)
        self.assertEqual(result.swaps[0].quote_usd, 0)
        self.assertFalse(result.swaps[0].price_usable)
        self.assertIsNone(result.swaps[0].total_fee_fraction)

    def test_subcent_trade_remains_flow_but_is_not_a_price_reference(self):
        event = {"event": "BuyEvent", "pool": POOL, "user": "buyer",
                 "base_amount_out": 2088, "quote_amount_in": 5}
        with patch("rl_trader.curve_decode.transaction_events", return_value=[event]):
            result = decode_curve_transaction(transaction(), "mint", POOL, WSOL_MINT, 100.,
                                              retain_unpriced_flow=True)
        self.assertAlmostEqual(result.swaps[0].quote_usd, .0000005)
        self.assertGreater(result.swaps[0].execution_price_usd, 0)
        self.assertFalse(result.swaps[0].price_usable)

    def test_actual_dust_fees_can_exceed_raw_trade_amount(self):
        event = {"event": "BuyEvent", "pool": POOL, "user": "buyer",
                 "base_amount_out": 1, "quote_amount_in": 1,
                 "lp_fee": 1, "protocol_fee": 1, "coin_creator_fee": 1}
        with patch("rl_trader.curve_decode.transaction_events", return_value=[event]):
            result = decode_curve_transaction(transaction(), "mint", POOL, WSOL_MINT, 1.)
        self.assertEqual(result.swaps[0].total_fee_fraction, 3.)
        self.assertEqual(result.swaps[0].quote_usd, 1e-9)

    def test_matches_event_units_and_final_physical_balances(self):
        result = decode_curve_transaction(transaction(), "mint", POOL, WSOL_MINT, 3.0)
        self.assertAlmostEqual(result.token_reserve, 204523697.136743)
        self.assertAlmostEqual(result.real_quote_reserve_usd, 68.393530155 * 3)
        self.assertAlmostEqual(result.virtual_quote_reserve_usd, 17.584505288 * 3)
        self.assertEqual(result.total_supply, 10**9)
        self.assertEqual(len(result.swaps), 1)
        self.assertAlmostEqual(result.swaps[0].quote_usd, .987478891 * 3)

    def test_compacted_or_missing_events_cannot_become_zero_activity(self):
        tx = transaction()
        tx["archiveProjection"] = "swap-decoder-input-v1"
        with self.assertRaisesRegex(ValueError, "discarded"):
            decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1.0)
        del tx["archiveProjection"]
        tx["meta"]["innerInstructions"] = []
        with self.assertRaisesRegex(ValueError, "lacks authenticated"):
            decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1.0)

    def test_virtual_only_boost_keeps_unchanged_real_reserves(self):
        tx = transaction()
        tx["meta"]["postTokenBalances"] = tx["meta"]["preTokenBalances"]
        raw = (hashlib.sha256(b"event:InitBoostEvent").digest()[:8]
               + (1787544070).to_bytes(8, "little") + bytes(64) + b58decode(POOL)
               + (20_000_000_000).to_bytes(16, "little", signed=True)
               + (67405853768).to_bytes(8, "little"))
        tx["meta"]["innerInstructions"][0]["instructions"][0]["data"] = b58encode(EVENT_CPI_PREFIX + raw)
        result = decode_curve_transaction(tx, "mint", POOL, WSOL_MINT, 1.0)
        self.assertEqual(result.virtual_quote_reserve_usd, 20)
        self.assertAlmostEqual(result.real_quote_reserve_usd, 67.405853768)
        self.assertEqual(result.swaps, ())
