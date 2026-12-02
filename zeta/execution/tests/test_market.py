"""Behavioral tests for graduation lifetime, atomic transactions and isolation."""

import base64, hashlib, struct, unittest
from solders.pubkey import Pubkey
from zeta.execution.market import Market, MarketDataError, PUMP, WSOL, DISC
from zeta.execution.pump_events import PROGRAM, EVENT_CPI_PREFIX, LAYOUTS
from zeta.execution.base58 import b58encode

POOL = str(Pubkey.from_bytes(bytes([3]) * 32))
MINT = str(Pubkey.from_bytes(bytes([4]) * 32))


def migration(pool=POOL, mint=MINT, quote=WSOL, start=1000):
    return (
        DISC
        + bytes(32)
        + bytes(Pubkey.from_string(mint))
        + bytes(24)
        + bytes(32)
        + struct.pack("<q", start)
        + bytes(Pubkey.from_string(pool))
        + bytes(Pubkey.from_string(quote))
    )


def buy(pool=POOL, timestamp=1001):
    values = {
        "timestamp": timestamp,
        "base_amount_out": 1000000,
        "quote_amount_in_with_lp_fee": 10000000,
        "pool_quote_token_reserves": 1000000000,
        "pool": pool,
        "virtual_quote_reserves": 0,
    }
    out = hashlib.sha256(b"event:BuyEvent").digest()[:8]
    for field, kind in LAYOUTS["BuyEvent"]:
        if field == "pool_creator_fees":
            break  # Legacy published-layout fixture.
        if kind == "string":
            out += struct.pack("<I", 3) + b"buy"
        elif kind == "pubkey":
            out += bytes(
                Pubkey.from_string(
                    values.get(field, "11111111111111111111111111111111")
                )
            )
        else:
            out += int(values.get(field, 0)).to_bytes(
                {"u64": 8, "i64": 8, "i128": 16, "bool": 1}[kind],
                "little",
                signed=kind.startswith("i"),
            )
    return out


def transaction(signature, events, keys=(POOL,), mint=MINT):
    return {
        "version": 0,
        "transaction": {
            "signatures": [signature],
            "message": {"accountKeys": list(keys), "instructions": []},
        },
        "meta": {
            "err": None,
            "innerInstructions": [
                {
                    "instructions": [
                        {
                            "programId": program,
                            "data": b58encode(EVENT_CPI_PREFIX + data),
                        }
                        for program, data in events
                    ]
                }
            ],
            "postTokenBalances": [{"mint": mint, "uiTokenAmount": {"decimals": 6}}],
        },
    }


class MarketTests(unittest.TestCase):
    def test_backlogged_swap_does_not_refresh_mark_clock(self):
        m = Market()
        tx = transaction("old", [(PUMP, migration()), (PROGRAM, buy())])
        m.consume(tx, 10, 100.0, 1185, 3)
        self.assertEqual(m.marks[MINT][1], 1001)

    def test_recorded_mainnet_graduation(self):
        import json
        from pathlib import Path
        from zeta.execution.market import migrations

        fixture = json.loads(
            (Path(__file__).parent / "fixtures/graduation_mainnet.json").read_text()
        )
        tx = transaction(fixture["source_signature"], [])
        tx["meta"]["innerInstructions"] = [
            {"instructions": [{"programId": PUMP, "data": fixture["cpi_base58"]}]}
        ]
        self.assertEqual(list(migrations(tx)), [fixture["expected"]])

    def test_migration_and_multiple_swaps_same_atomic_transaction(self):
        m = Market()
        tx = transaction(
            "one", [(PUMP, migration()), (PROGRAM, buy()), (PROGRAM, buy())]
        )
        signals = m.consume(tx, 10, 100.0, 1001, 3)
        self.assertEqual(len(signals), 1)
        self.assertAlmostEqual(m.coins[POOL]["features"].volume, 2.0)
        self.assertEqual(m.counts["graduations"], 1)
        self.assertEqual(m.consume(tx, 10, 100.0, 1001, 3), [])

    def test_unrelated_unknown_schema_does_not_poison_watched_coin(self):
        m = Market()
        m.consume(transaction("migration", [(PUMP, migration())]), 10, 100.0, 1000, 1)
        other = str(Pubkey.from_bytes(bytes([7]) * 32))
        self.assertEqual(
            m.consume(
                transaction(
                    "other", [(PROGRAM, buy(other) + bytes(16))], keys=(other,)
                ),
                11,
                100.0,
                1001,
                1,
            ),
            [],
        )
        self.assertTrue(m.coins[POOL]["eligible"])
        with self.assertRaises(MarketDataError):
            m.consume(
                transaction("bad", [(PROGRAM, buy() + bytes(16))]), 11, 100.0, 1001, 2
            )
        self.assertFalse(m.coins[POOL]["eligible"])
        self.assertEqual(m.gaps, 0)

    def test_missing_or_reversed_order_disables_affected_coin(self):
        for index in (None, 0):
            m = Market()
            m.consume(
                transaction("a", [(PUMP, migration()), (PROGRAM, buy())]),
                10,
                100.0,
                1001,
                1,
            )
            with self.assertRaises(MarketDataError):
                m.consume(transaction("b", [(PROGRAM, buy())]), 10, 100.0, 1001, index)
            self.assertFalse(m.coins[POOL]["eligible"])

    def test_expiry_keeps_owned_position_marks_but_no_new_signals(self):
        m = Market()
        m.consume(
            transaction("a", [(PUMP, migration()), (PROGRAM, buy())]),
            10,
            100.0,
            1001,
            1,
        )
        m.expire(44200, [MINT])
        self.assertIn(POOL, m.coins)
        self.assertIn(MINT, m.marks)
        self.assertEqual(
            m.consume(transaction("late", [(PROGRAM, buy())]), 11, 100.0, 44200, 1), []
        )
        m.expire(44200, [])
        self.assertNotIn(POOL, m.coins)
        self.assertNotIn(MINT, m.marks)

    def test_disconnected_history_never_reenters_on_duplicate_migration(self):
        m = Market()
        m.consume(transaction("a", [(PUMP, migration())]), 10, 100.0, 1000, 1)
        m.disconnected()
        m.consume(transaction("b", [(PUMP, migration())]), 11, 100.0, 1001, 1)
        self.assertFalse(m.coins[POOL]["eligible"])

    def test_non_sol_discovered_without_model_admission(self):
        m = Market()
        m.consume(transaction("a", [(PUMP, migration(quote=MINT))]), 10, 100.0, 1000, 1)
        self.assertEqual(m.counts["graduations"], 1)
        self.assertEqual(m.counts["non_sol_graduations"], 1)
        self.assertFalse(m.coins[POOL]["eligible"])
        self.assertIsNone(m.coins[POOL]["features"])

    def test_native_sol_migration_normalized(self):
        m = Market()
        m.consume(
            transaction(
                "a", [(PUMP, migration(quote="11111111111111111111111111111111"))]
            ),
            10,
            100.0,
            1000,
            1,
        )
        self.assertTrue(m.coins[POOL]["eligible"])
