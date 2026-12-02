import base64
import copy
import json
from pathlib import Path
import unittest
from zeta.execution.order_validation import validate_order

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence/orders_20261005"


class OrderTests(unittest.TestCase):
    def quote(self, side="buy"):
        return json.loads((EVIDENCE / (side + "_build.json")).read_text())

    def validate(self, q, side="buy"):
        validate_order(
            q,
            "GwYpQiy3XvgxRJCR9c3zaJpyzDsirpsy4rGzwP9WFo9L",
            "B2hMdbYBG5nNfR5iQweqYoSnwfXEi5HRc1q9hHTvpump",
            "DREbuv4GwHUDfsVf9vh2pumZgkjwUm7pqacQ4Ypfkd6y",
            side,
            int(q["inAmount"]),
            100,
        )

    def test_captured_buy_and_sell(self):
        for side in ("buy", "sell"):
            self.validate(self.quote(side), side)

    def test_encoded_trade_tampering(self):
        for offset in (0, 8, 16, 24, 26, 28, 30, 34, 35, 37, 38):
            with self.subTest(offset=offset):
                q = self.quote()
                d = bytearray(base64.b64decode(q["swapInstruction"]["data"]))
                d[offset] ^= 1
                q["swapInstruction"]["data"] = base64.b64encode(d).decode()
                with self.assertRaises(ValueError):
                    self.validate(q)

    def test_destination_pool_and_mint_tampering(self):
        for index in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 15, 16, 17, 22, 23):
            with self.subTest(index=index):
                q = self.quote()
                q["swapInstruction"]["accounts"][index]["pubkey"] = (
                    "11111111111111111111111111111111"
                )
                with self.assertRaises(ValueError):
                    self.validate(q)

    def test_setup_and_cleanup_theft(self):
        q = self.quote()
        q["setupInstructions"][1]["accounts"][1]["pubkey"] = q["inputMint"]
        with self.assertRaises(ValueError):
            self.validate(q)
        q = self.quote()
        q["cleanupInstruction"]["accounts"][0]["pubkey"] = q["swapInstruction"][
            "accounts"
        ][2]["pubkey"]
        with self.assertRaises(ValueError):
            self.validate(q)

    def test_hidden_instruction_and_extra_signer(self):
        q = self.quote()
        q["otherInstructions"] = [copy.deepcopy(q["swapInstruction"])]
        with self.assertRaises(ValueError):
            self.validate(q)
        q = self.quote()
        q["swapInstruction"]["accounts"][11]["isSigner"] = True
        with self.assertRaises(ValueError):
            self.validate(q)

    def test_quote_cannot_promise_unencoded_minimum(self):
        q = self.quote()
        q["otherAmountThreshold"] = q["outAmount"]
        with self.assertRaises(ValueError):
            self.validate(q)


class UnsignedBrokerTests(unittest.IsolatedAsyncioTestCase):
    def broker(self):
        from solders.pubkey import Pubkey
        from zeta.execution.broker import Broker
        from zeta.execution.config import Settings

        q = json.loads((EVIDENCE / "buy_build.json").read_text())
        owner = q["swapInstruction"]["accounts"][0]["pubkey"]

        class PublicOnly:
            def pubkey(self):
                return Pubkey.from_string(owner)

        class RPC:
            async def call(self, method, args):
                if method == "getAccountInfo":
                    addresses = q["addressesByLookupTableAddress"][args[0]]
                    data = bytes(56) + b"".join(
                        bytes(Pubkey.from_string(v)) for v in addresses
                    )
                    return {
                        "value": {
                            "owner": "AddressLookupTab1e1111111111111111111111111",
                            "data": [base64.b64encode(data).decode(), "base64"],
                        }
                    }
                if method == "getLatestBlockhash":
                    return {
                        "value": {
                            "blockhash": "11111111111111111111111111111111",
                            "lastValidBlockHeight": 100,
                        }
                    }
                if method == "getFeeForMessage":
                    return {"value": 10000}
                if method == "getMultipleAccounts":
                    return {"value": [{"lamports": 250000000}, None, None]}
                if method == "simulateTransaction":
                    from solders.transaction import VersionedTransaction
                    from solders.signature import Signature

                    tx = VersionedTransaction.from_bytes(base64.b64decode(args[0]))
                    assert list(tx.signatures) == [Signature.default()]
                    assert args[1]["sigVerify"] is False
                    data = (
                        bytes(Pubkey.from_string(q["outputMint"]))
                        + bytes(Pubkey.from_string(owner))
                        + int(q["outAmount"]).to_bytes(8, "little")
                    )
                    return {
                        "value": {
                            "err": None,
                            "unitsConsumed": 140000,
                            "accounts": [
                                {"lamports": 242000000},
                                {"data": [base64.b64encode(data).decode(), "base64"]},
                            ],
                        }
                    }
                raise AssertionError("Unexpected RPC call: " + method)

        broker = Broker(
            None,
            RPC(),
            PublicOnly(),
            None,
            Settings(
                slippage_bps=100, max_fee_lamports=10000, max_setup_lamports=5000000
            ),
        )

        async def request(*args):
            return q

        broker.request = request
        p = {
            "mint": q["outputMint"],
            "pool": q["routePlan"][0]["swapInfo"]["ammKey"],
            "cost_lamports": int(q["inAmount"]),
            "protected_lamports": 125751660,
        }
        return broker, p

    async def test_simulation_needs_no_private_key(self):
        broker, p = self.broker()
        result = await broker.build_unsigned(p, "buy")
        self.assertNotIn("signature", result)
        self.assertGreater(result["simulation"]["received_tokens"], 0)

    async def test_false_lookup_mapping_rejected(self):
        broker, p = self.broker()
        original = broker.rpc.call

        async def call(method, args):
            result = await original(method, args)
            if method == "getAccountInfo":
                raw = bytearray(base64.b64decode(result["value"]["data"][0]))
                raw[-1] ^= 1
                result["value"]["data"][0] = base64.b64encode(raw).decode()
            return result

        broker.rpc.call = call
        with self.assertRaisesRegex(ValueError, "Lookup table mapping mismatch"):
            await broker.build_unsigned(p, "buy")

    async def test_existing_wrapped_sol_cannot_be_swept_into_proceeds(self):
        broker, p = self.broker()
        original = broker.rpc.call

        async def call(method, args):
            result = await original(method, args)
            if method == "getMultipleAccounts":
                result["value"][2] = {"lamports": 1488440}
            return result

        broker.rpc.call = call
        with self.assertRaisesRegex(ValueError, "Existing wrapped SOL"):
            await broker.build_unsigned(p, "buy")
