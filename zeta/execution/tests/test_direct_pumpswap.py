"""Pinned mainnet fixture math plus isolated direct transaction safety checks."""

import asyncio, base64, copy, json, struct, unittest
from pathlib import Path
from types import SimpleNamespace
from solders.hash import Hash
from solders.transaction import VersionedTransaction
from zeta.execution.config import Settings, PILOT_LIMITS
from zeta.execution.direct_pumpswap import *

FIX = Path(__file__).parent / "fixtures/direct_pumpswap.json"


class DirectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = json.loads(FIX.read_text())
        self.p = self.fixture["position"]
        self.accounts = copy.deepcopy(self.fixture["accounts"])
        self.owner = self.fixture["owner"]
        outer = self

        class RPC:
            def __init__(self):
                self.calls = []
                self.sim_error = None
                self.fee = 10000
                self.extra_setup = 0
                self.wallet_credit = 0
                self.token_shift = 0
                self.sell = False

            async def call(self, method, params):
                self.calls.append(method)
                if method == "getMultipleAccounts":
                    return {
                        "context": {"slot": 123},
                        "value": [outer.accounts.get(a) for a in params[0]],
                    }
                if method == "getLatestBlockhash":
                    return {
                        "value": {
                            "blockhash": str(Hash.default()),
                            "lastValidBlockHeight": 100,
                        }
                    }
                if method == "getFeeForMessage":
                    return {"value": self.fee}
                if method == "simulateTransaction":
                    tx = VersionedTransaction.from_bytes(base64.b64decode(params[0]))
                    assert all(bytes(x) == bytes(64) for x in tx.signatures)
                    assert params[1]["sigVerify"] is False
                    ix = next(
                        x
                        for x in tx.message.instructions
                        if str(tx.message.account_keys[x.program_id_index]) == PROGRAM
                    )
                    amount, minimum = struct.unpack("<QQ", bytes(ix.data)[8:])
                    out = minimum
                    wallet = copy.deepcopy(outer.accounts[outer.owner])
                    base = copy.deepcopy(
                        outer.accounts[
                            associated(outer.owner, outer.p["mint"], TOKEN22)
                        ]
                    )
                    data = bytearray(raw(base))
                    current = int.from_bytes(data[64:72], "little")
                    data[64:72] = (
                        current - amount + self.token_shift
                        if self.sell
                        else current + out
                    ).to_bytes(8, "little")
                    base["data"][0] = base64.b64encode(data).decode()
                    wallet["lamports"] += (
                        out - self.fee
                        if self.sell
                        else -amount - self.fee - self.extra_setup
                    ) + self.wallet_credit
                    base["lamports"] += self.extra_setup
                    return {
                        "value": {
                            "err": self.sim_error,
                            "accounts": [wallet, base, None, None],
                            "unitsConsumed": 80000,
                        }
                    }
                raise AssertionError("Unexpected RPC (including any send): " + method)

        self.rpc = RPC()
        self.b = DirectPumpSwapBroker(
            None,
            self.rpc,
            SimpleNamespace(pubkey=lambda: key(self.owner)),
            None,
            Settings(**PILOT_LIMITS),
        )

    def fields(self):
        a = self.accounts
        p = decode(a[self.p["pool"]], "Pool", PROGRAM)
        return (
            p,
            decode(a[GLOBAL], "GlobalConfig", PROGRAM),
            decode(a[FEES], "FeeConfig", FEE_PROGRAM),
            token(
                a[p["pool_base_token_account"]], p["base_mint"], self.p["pool"], TOKEN22
            ),
            token(a[p["pool_quote_token_account"]], WSOL, self.p["pool"], TOKEN),
            mint_supply(a[p["base_mint"]]),
        )

    def test_quote_matches_observed_unsigned_mainnet_buy(self):
        self.assertEqual(
            quote(*self.fields(), self.p["cost_lamports"], "buy"),
            self.fixture["expected_output"],
        )

    def test_wrong_account_owner_rejected(self):
        a = copy.deepcopy(self.accounts[GLOBAL])
        a["owner"] = SYSTEM
        with self.assertRaises(ValueError):
            decode(a, "GlobalConfig", PROGRAM)

    def test_truncated_pool_rejected(self):
        a = copy.deepcopy(self.accounts[self.p["pool"]])
        a["data"][0] = base64.b64encode(raw(a)[:100]).decode()
        with self.assertRaises(ValueError):
            decode(a, "Pool", PROGRAM)

    def test_sell_respects_unswept_fees(self):
        p, g, f, base, physical, supply = self.fields()
        p["protocol_fees"] = physical
        with self.assertRaisesRegex(ValueError, "real reserves"):
            quote(p, g, f, base, physical, supply, base, "sell")

    def test_disabled_buy_rejected(self):
        p, g, f, base, physical, supply = self.fields()
        g["disable_flags"] = 8
        with self.assertRaises(ValueError):
            quote(p, g, f, base, physical, supply, 10000, "buy")

    async def test_direct_buy_binds_amount_minimum_pool_and_wallet(self):
        b = await self.b.build_unsigned(self.p, "buy")
        tx = VersionedTransaction.from_bytes(base64.b64decode(b["wire"]))
        i = next(
            x
            for x in tx.message.instructions
            if str(tx.message.account_keys[x.program_id_index]) == PROGRAM
        )
        self.assertEqual(bytes(i.data)[:8], bytes([194, 171, 28, 70, 104, 77, 91, 47]))
        self.assertEqual(
            struct.unpack("<QQ", bytes(i.data)[8:]),
            (self.p["cost_lamports"], b["quote"]["minimum_output"]),
        )
        self.assertEqual(str(tx.message.account_keys[i.accounts[0]]), self.p["pool"])
        self.assertEqual(str(tx.message.account_keys[i.accounts[1]]), self.owner)
        self.assertLessEqual(len(bytes(tx)), 1232)
        self.assertEqual(b["quote"]["source"], "direct_pumpswap")
        self.assertGreater(b["quote"]["minimum_output"], 0)

    async def test_direct_sell_binds_exact_lot(self):
        addr = associated(self.owner, self.p["mint"], TOKEN22)
        a = self.accounts[addr]
        data = bytearray(raw(a))
        data[64:72] = (1234567).to_bytes(8, "little")
        a["data"][0] = base64.b64encode(data).decode()
        self.rpc.sell = True
        p = dict(self.p, tokens=1234567)
        b = await self.b.build_unsigned(p, "sell")
        self.assertEqual(b["quote"]["input_amount"], 1234567)
        self.assertEqual(b["simulation"]["received_tokens"], 1234567)
        self.assertEqual(b["quote"]["minimum_output"], 0)
        tx = VersionedTransaction.from_bytes(base64.b64decode(b["wire"]))
        ix = next(
            x
            for x in tx.message.instructions
            if str(tx.message.account_keys[x.program_id_index]) == PROGRAM
        )
        self.assertEqual(struct.unpack("<QQ", bytes(ix.data)[8:]), (1234567, 0))
        # Mock sim pays zero SOL: the full-lot exit must still pass; only network fee is debited.
        self.assertEqual(b["simulation"]["wallet_debit_lamports"], 10000)

    async def test_unique_lot_messages_fit_packet(self):
        a = await self.b.build_unsigned(dict(self.p, id="a" * 32), "buy")
        b = await self.b.build_unsigned(dict(self.p, id="b" * 32), "buy")
        self.assertNotEqual(a["wire"], b["wire"])
        self.assertLessEqual(len(base64.b64decode(a["wire"])), 1232)

    async def test_sell_does_not_infer_fill_from_unrelated_balance_changes(self):
        addr = associated(self.owner, self.p["mint"], TOKEN22)
        data = bytearray(raw(self.accounts[addr]))
        data[64:72] = (1234567).to_bytes(8, "little")
        self.accounts[addr]["data"][0] = base64.b64encode(data).decode()
        self.rpc.sell = True
        self.rpc.token_shift = 500
        self.rpc.wallet_credit = -100000
        built = await self.b.build_unsigned(dict(self.p, tokens=1234567), "sell")
        self.assertEqual(built["quote"]["input_amount"], 1234567)
        self.rpc.sim_error = {"InstructionError": [1, "Custom"]}
        with self.assertRaises(BuildError):
            await self.b.build_unsigned(dict(self.p, tokens=1234567), "sell")

    async def test_insufficient_inventory_rejected(self):
        with self.assertRaisesRegex(BuildError, "Insufficient inventory"):
            await self.b.build_unsigned(dict(self.p, tokens=1234567), "sell")

    async def test_existing_wsol_rejected(self):
        self.accounts[associated(self.owner, WSOL, TOKEN)] = {"lamports": 1}
        with self.assertRaisesRegex(BuildError, "Existing wrapped SOL"):
            await self.b.build_unsigned(self.p, "buy")

    async def test_fee_limit_rejected(self):
        self.rpc.fee = 10001
        with self.assertRaisesRegex(BuildError, "Fee exceeds"):
            await self.b.build_unsigned(self.p, "buy")

    async def test_protected_balance_rejected(self):
        p = dict(self.p, protected_lamports=10**12)
        with self.assertRaisesRegex(BuildError, "Protected wallet"):
            await self.b.build_unsigned(p, "buy")

    async def test_setup_limit_rejected(self):
        self.rpc.extra_setup = 5000001
        with self.assertRaisesRegex(BuildError, "Setup exceeds"):
            await self.b.build_unsigned(self.p, "buy")

    async def test_slippage_simulation_rejected_without_signing(self):
        self.rpc.sim_error = {"InstructionError": [6, {"Custom": 6040}]}
        with self.assertRaises(BuildError) as error:
            await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(
            error.exception.instruction_error, {"index": 6, "custom_code": 6040}
        )
        self.assertNotIn("sendTransaction", self.rpc.calls)

    async def test_concurrent_wallet_credit_cannot_hide_setup(self):
        self.rpc.extra_setup = 1513840
        self.rpc.wallet_credit = 2_000_000
        built = await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(built["simulation"]["setup_lamports"], 1513840)

    async def test_cached_discovery_still_validates_fresh_pool(self):
        first = await self.b.build_unsigned(self.p, "buy")
        self.rpc.calls.clear()
        second = await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(self.rpc.calls.count("getMultipleAccounts"), 2)
        self.assertEqual(
            first["quote"],
            second["quote"] | {"created_at": first["quote"]["created_at"]},
        )
        self.assertEqual(first["wire"], second["wire"])
        self.accounts[self.p["pool"]]["owner"] = SYSTEM
        with self.assertRaisesRegex(BuildError, "Account program mismatch"):
            await self.b.build_unsigned(self.p, "buy")

    async def test_independent_rpc_requests_overlap(self):
        original = self.rpc.call
        block_started = asyncio.Event()
        simulation_started = asyncio.Event()

        async def call(method, params):
            if method == "getLatestBlockhash":
                block_started.set()
            if method == "getMultipleAccounts" and params[0] == [self.p["pool"]]:
                await asyncio.wait_for(block_started.wait(), 1)
            if method == "simulateTransaction":
                simulation_started.set()
            if method == "getFeeForMessage":
                await asyncio.wait_for(simulation_started.wait(), 1)
            return await original(method, params)

        self.rpc.call = call
        built = await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(
            built["quote"]["expected_output"], self.fixture["expected_output"]
        )

    async def test_parallel_simulation_transport_error_remains_diagnostic(self):
        original = self.rpc.call

        async def call(method, params):
            if method == "simulateTransaction":
                raise TimeoutError("synthetic")
            return await original(method, params)

        self.rpc.call = call
        with self.assertRaises(BuildError) as caught:
            await self.b.build_unsigned(self.p, "buy")
        self.assertEqual(caught.exception.stage, "simulation")
        self.assertEqual(caught.exception.error_type, "TimeoutError")

    async def test_failed_discovery_cleans_up_pending_blockhash_request(self):
        original = self.rpc.call
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def call(method, params):
            if method == "getLatestBlockhash":
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            if method == "getMultipleAccounts":
                await started.wait()
                raise TimeoutError("synthetic")
            return await original(method, params)

        self.rpc.call = call
        with self.assertRaises(BuildError):
            await self.b.build_unsigned(self.p, "buy")
        self.assertTrue(cancelled.is_set())
