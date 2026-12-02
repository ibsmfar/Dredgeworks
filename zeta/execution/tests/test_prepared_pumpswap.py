"""Prepared orders: reference parity, stale-state handling and zero dispatch RPC."""

import asyncio, base64, copy, json, struct, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from solders.hash import Hash
from solders.transaction import VersionedTransaction
from zeta.execution.config import Settings, PILOT_LIMITS
from zeta.execution.direct_pumpswap import (
    PROGRAM,
    WSOL,
    TOKEN,
    TOKEN22,
    SYSTEM,
    key,
    associated,
    pda,
    raw,
)
from zeta.execution.prepared_pumpswap import PreparedPumpSwapBroker
from zeta.execution.broker import BuildError


class PreparedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture = json.loads(
            (Path(__file__).parent / "fixtures/direct_pumpswap.json").read_text()
        )
        self.fixture = fixture
        self.p = dict(fixture["position"], id="a" * 32, tokens=1234567)
        self.accounts = copy.deepcopy(fixture["accounts"])
        outer = self

        class RPC:
            def __init__(self):
                self.calls = []
                self.slot = 123

            async def call(self, method, params):
                self.calls.append(method)
                if method == "getMultipleAccounts":
                    return {
                        "context": {"slot": self.slot},
                        "value": [outer.accounts.get(a) for a in params[0]],
                    }
                if method == "getLatestBlockhash":
                    return {
                        "value": {
                            "blockhash": str(Hash.default()),
                            "lastValidBlockHeight": 100,
                        }
                    }
                if method == "getMinimumBalanceForRentExemption":
                    return (params[0] + 128) * 6960
                raise AssertionError("Unexpected dispatch RPC: " + method)

        self.rpc = RPC()
        self.b = PreparedPumpSwapBroker(
            None,
            self.rpc,
            SimpleNamespace(pubkey=lambda: key(fixture["owner"])),
            None,
            Settings(**PILOT_LIMITS),
        )

    async def ready(self):
        await asyncio.gather(self.b.refresh_block(), self.b.refresh_rent())
        await self.b.refresh_pools({self.p["pool"]: {"mint": self.p["mint"]}})
        self.assertIn(self.p["pool"], self.b.prepared_pools)

    def instruction(self, built):
        tx = VersionedTransaction.from_bytes(base64.b64decode(built["wire"]))
        return tx, next(
            ix
            for ix in tx.message.instructions
            if str(tx.message.account_keys[ix.program_id_index]) == PROGRAM
        )

    async def test_ready_buy_matches_reference_quote_without_rpc_or_simulation(self):
        await self.ready()
        self.rpc.calls.clear()
        built = await self.b.build_unsigned(self.p, "buy")
        tx, ix = self.instruction(built)
        self.assertEqual(self.rpc.calls, [])
        self.assertEqual(
            built["quote"]["expected_output"], self.fixture["expected_output"]
        )
        self.assertEqual(
            struct.unpack("<QQ", bytes(ix.data)[8:]),
            (self.p["cost_lamports"], self.fixture["expected_output"] * 9900 // 10000),
        )
        self.assertLessEqual(len(bytes(tx)), 1232)
        self.assertEqual(built["costs"]["fee_lamports"], 10000)
        self.assertEqual(built["costs"]["setup_lamports"], self.b.rent[137])

    async def test_stale_market_does_not_hold_up_exact_sell(self):
        await self.ready()
        c = self.b.prepared_pools[self.p["pool"]]
        c["market_at"] -= 100
        c["metadata_at"] -= 100
        c["base"] = 0
        c["physical"] = 0
        self.rpc.calls.clear()
        built = await self.b.build_unsigned(self.p, "sell")
        tx, ix = self.instruction(built)
        self.assertEqual(self.rpc.calls, [])
        self.assertEqual(struct.unpack("<QQ", bytes(ix.data)[8:]), (1234567, 0))
        self.assertIsNone(built["quote"]["expected_output"])

    async def test_stale_buy_and_blockhash_rejected_without_remote_wait(self):
        await self.ready()
        self.b.prepared_pools[self.p["pool"]]["market_at"] -= 2
        with self.assertRaisesRegex(BuildError, "Prepared buy state stale"):
            await self.b.build_unsigned(self.p, "buy")
        self.b.block = (self.b.block[0], time.monotonic() - 3)
        with self.assertRaisesRegex(BuildError, "Prepared blockhash stale"):
            await self.b.build_unsigned(self.p, "sell")

    async def test_unknown_pool_is_explicit_and_does_not_fall_back_to_simulation(self):
        self.assertFalse(self.b.exit_ready(self.p))
        with self.assertRaisesRegex(BuildError, "Pool preparation unavailable"):
            await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(self.rpc.calls, [])

    async def test_exit_readiness_needs_identity_and_blockhash_but_not_price(self):
        await self.ready()
        self.assertTrue(self.b.exit_ready(self.p))
        self.b.prepared_pools[self.p["pool"]]["market_at"] = 0
        self.assertTrue(self.b.exit_ready(self.p))
        self.b.block = (self.b.block[0], time.monotonic() - 3)
        self.assertFalse(self.b.exit_ready(self.p))

    async def test_invalid_pool_removed_in_background(self):
        await self.ready()
        self.accounts[self.p["pool"]]["owner"] = SYSTEM
        await self.b.refresh_pools({self.p["pool"]: {"mint": self.p["mint"]}})
        self.assertNotIn(self.p["pool"], self.b.prepared_pools)

    async def test_confirmed_fill_removes_redundant_deposit_estimate(self):
        await self.ready()
        before = await self.b.build_unsigned(self.p, "buy")
        self.assertGreater(before["costs"]["setup_lamports"], 0)
        self.b.observe_fill(self.p, "buy")
        after = await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(after["costs"]["setup_lamports"], 0)

    async def test_missing_destination_setup_includes_token2022_rent(self):
        self.accounts[associated(self.fixture["owner"], self.p["mint"], TOKEN22)] = None
        await self.ready()
        built = await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(
            built["costs"]["setup_lamports"], self.b.rent[170] + self.b.rent[137]
        )

    async def test_shared_config_keeps_each_batch_bank(self):
        groups = [
            [str(i) + "-" + str(j) for j in range(10)] + ["shared"] for i in range(11)
        ]
        n = 0

        async def accounts(addresses):
            nonlocal n
            n += 1
            return {"context": {"slot": n}, "value": [{"bank": n} for a in addresses]}

        self.b.accounts = accounts
        result = await self.b.account_batches(groups)
        self.assertEqual(result["0-0"]["shared"][1], 1)
        self.assertEqual(result["10-0"]["shared"][1], 2)

    async def test_concurrent_orders_have_unique_messages_and_no_rpc(self):
        await self.ready()
        self.rpc.calls.clear()
        built = await asyncio.gather(
            *(self.b.build_unsigned(dict(self.p, id=str(i)), "buy") for i in range(23))
        )
        self.assertEqual(len({x["wire"] for x in built}), 23)
        self.assertEqual(self.rpc.calls, [])

    async def test_stream_updates_reserves_and_rejects_reversed_or_stale_updates(self):
        await self.ready()
        c = self.b.prepared_pools[self.p["pool"]]
        pool = c["pool"]
        event = {
            "slot": 124,
            "transactionIndex": 2,
            "_zeta_received_at": time.time(),
            "transaction": {
                "version": 0,
                "blockTime": int(time.time()),
                "transaction": {
                    "signatures": ["synthetic"],
                    "message": {
                        "accountKeys": [
                            pool["pool_base_token_account"],
                            pool["pool_quote_token_account"],
                        ],
                        "instructions": [],
                    },
                },
                "meta": {
                    "err": None,
                    "postTokenBalances": [
                        {"accountIndex": 0, "uiTokenAmount": {"amount": "11"}},
                        {"accountIndex": 1, "uiTokenAmount": {"amount": "22"}},
                    ],
                },
            },
        }
        swaps = [
            {
                "event": "BuyEvent",
                "pool": self.p["pool"],
                "virtual_quote_reserves": pool["virtual_quote_reserves"],
            }
        ]
        with patch(
            "zeta.execution.prepared_pumpswap.transaction_events", return_value=swaps
        ):
            self.b.observe_transaction(event)
            self.assertEqual((c["base"], c["physical"], c["order"]), (11, 22, (124, 2)))
            event["transaction"]["meta"]["postTokenBalances"][0]["uiTokenAmount"][
                "amount"
            ] = "99"
            event["transactionIndex"] = 1
            self.b.observe_transaction(event)
            self.assertEqual(c["base"], 11)
            event["transactionIndex"] = 3
            event["_zeta_received_at"] -= 5
            self.b.observe_transaction(event)
            self.assertEqual(c["base"], 11)
            event["_zeta_received_at"] = time.time()
            swaps[0]["virtual_quote_reserves"] += 1
            self.b.observe_transaction(event)
            self.assertEqual(c["market_at"], 0)
            self.assertIn(self.p["pool"], self.b.refresh_requested)
