import base64
import unittest

from rl_trader.pumpswap_events import decode_event, transaction_events, PROGRAM, EVENT_CPI_PREFIX
from probe_pump_migrations_helius import b58encode


# First buy CPI event in on-chain signature
# YCRweHt6D4m8AmRhB3ueo7g4xNnXgC1nq5y5c5sVr38d2RASWiTXg8a8pwi8kvZYwoTgtrrykzTKQnBKNfbj6xo
BUY = "Z/RSHyz1d3cGwotqAAAAAJkjsEYpAgAAAMqaOwAAAAAAAAAAAAAAAADKmjsAAAAAAAgBqSy8AABItLOxDwAAAGu72zoAAAAAAgAAAAAAAAB4AwMAAAAAAF0AAAAAAAAAQiGMAAAAAADjvt46AAAAACoUmDsAAAAAV15yix4kSdPcuyq3muVZpfc8Rs+PtOz+PgMl0Jj/Dc/ig23a7HKgD+vfqiJNtV1eq+vtrKziuOfEp7VgRZlGWiADz1CjptLm8SRUypZacHQh5PCLphRBjW7/IGU2z458QANbfyR8GD1fepghkqbk7jUXJRbyaCcyyGeQlOAAUTj/g4OBi6j6KMPNO21ek/n6uPCXm8NyFazFskaHe6jDybnwRqOiz07iErT6kv2dAPpPsLP8/TYeQK5TkflgNepjxKChhpaMmrbGFX0BbOKdG1Ksieb2PcVZwgmpxU/q0nIeAAAAAAAAAAU0LQAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAmSOwRikCAAADAAAAYnV5AAAAAAAAAAAAAAAAAAAAAIgTAAAAAAAAoRBGAAAAAADIQR4YBAAAAAAAAAAAAAAAAQCAxqR+jQMA"


class PumpSwapEventTests(unittest.TestCase):
    def test_actual_virtual_reserve_trade(self):
        event = decode_event(base64.b64decode(BUY))
        self.assertEqual(event["pool"], "6t3zyJct5o5p4pnLWc2HbMz34NP21a5KVx3KQUgdPKJW")
        self.assertEqual(event["virtual_quote_reserves"], 17584505288)
        self.assertEqual(event["base_supply"], 10**15)
        base = event["base_amount_out"]
        denominator = event["pool_base_token_reserves"] - base
        effective = event["pool_quote_token_reserves"] + event["virtual_quote_reserves"]
        expected = (effective * base + denominator - 1) // denominator
        self.assertEqual(expected, event["quote_amount_in"])
        physical = event["pool_quote_token_reserves"] * base // denominator
        self.assertLess(physical / expected, .80)
        self.assertEqual(event["user_quote_amount_in"], expected + event["lp_fee"]
                         + event["protocol_fee"] + event["coin_creator_fee"])

    def test_missing_is_not_zero_and_malformed_is_rejected(self):
        raw = base64.b64decode(BUY)
        event = decode_event(raw[:360])  # complete prefix through creator fees
        self.assertNotIn("virtual_quote_reserves", event)
        with self.assertRaisesRegex(ValueError, "truncated"):
            decode_event(raw[:-1])
        with self.assertRaisesRegex(ValueError, "unknown.*suffix"):
            decode_event(raw + b'\0')

    def test_program_scoping_and_cpi_log_dedup(self):
        encoded = b58encode(EVENT_CPI_PREFIX + base64.b64decode(BUY))
        tx = {"meta": {"err": None, "innerInstructions": [{"instructions": [
            {"programId": "unrelated", "data": encoded},
            {"programId": PROGRAM, "data": encoded},
        ]}], "logMessages": [f"Program {PROGRAM} invoke [1]", "Program data: " + BUY,
                              f"Program {PROGRAM} success"]}}
        self.assertEqual(len(transaction_events(tx)), 1)
        tx["meta"]["innerInstructions"] = []
        self.assertEqual(len(transaction_events(tx)), 1)
        tx["meta"]["err"] = {"InstructionError": [0, "Custom"]}
        self.assertEqual(transaction_events(tx), [])
