from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from probe_pump_migrations_helius import (
    MIGRATE_V2_INSTRUCTION_DISCRIMINATOR,
    PUMP_FUN_PROGRAM_ID,
    b58encode,
    decode_migrate_instructions_from_tx,
)


class MigrationDecoderTests(unittest.TestCase):
    def test_decodes_cpi_wrapped_migrate_v2(self) -> None:
        keys = [
            "outer-router",
            PUMP_FUN_PROGRAM_ID,
            "global",
            "withdraw-authority",
            "mint",
            "quote-mint",
            "bonding-curve",
            "associated-base",
            "associated-quote",
            "user",
            "system-program",
            "pump-amm",
            "pool",
        ]
        tx = {
            "slot": 123,
            "blockTime": 456,
            "transaction": {
                "signatures": ["signature"],
                "message": {
                    "accountKeys": keys,
                    "instructions": [
                        {"programIdIndex": 0, "accounts": [], "data": "1"}
                    ],
                },
            },
            "meta": {
                "err": None,
                "innerInstructions": [
                    {
                        "index": 0,
                        "instructions": [
                            {
                                "programIdIndex": 1,
                                "accounts": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
                                "data": b58encode(MIGRATE_V2_INSTRUCTION_DISCRIMINATOR),
                            }
                        ],
                    }
                ],
            },
        }

        events = decode_migrate_instructions_from_tx(tx)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].mint, "mint")
        self.assertEqual(events[0].pool, "pool")
        self.assertEqual(events[0].bonding_curve, "bonding-curve")
        self.assertEqual(events[0].quote_mint, "quote-mint")
        self.assertEqual(events[0].source, "migrate_instruction")

    def test_ignores_failed_wrapped_migration(self) -> None:
        tx = {
            "transaction": {"message": {"accountKeys": [], "instructions": []}},
            "meta": {"err": {"InstructionError": [0, "Custom"]}},
        }
        self.assertEqual(decode_migrate_instructions_from_tx(tx), [])


if __name__ == "__main__":
    unittest.main()
