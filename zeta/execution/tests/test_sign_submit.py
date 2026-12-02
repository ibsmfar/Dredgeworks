"""Automatic signing/submission tested with disposable keys and an in-process RPC.

No network, real wallet file, or funded account is used.
"""

import base64, tempfile, time, json, unittest
from pathlib import Path
from types import SimpleNamespace
from solders.keypair import Keypair
from solders.hash import Hash
from solders.message import MessageV0
from solders.transaction import VersionedTransaction
from solders.system_program import transfer, TransferParams
from zeta.execution.config import Settings, PILOT_LIMITS
from zeta.execution.broker import Broker
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.runtime import Runtime
from zeta.execution.__main__ import validate_launch


class SigningTests(unittest.IsolatedAsyncioTestCase):
    async def test_rebroadcast_preserves_signed_bytes_and_skips_preflight(self):
        key = Keypair()
        msg = MessageV0.try_compile(
            key.pubkey(),
            [
                transfer(
                    TransferParams(
                        from_pubkey=key.pubkey(),
                        to_pubkey=Keypair().pubkey(),
                        lamports=1,
                    )
                )
            ],
            [],
            Hash.default(),
        )
        tx = VersionedTransaction(msg, [key])
        wire = base64.b64encode(bytes(tx)).decode()
        sig = str(tx.signatures[0])
        calls = []

        class RPC:
            async def call(self, method, params):
                calls.append((method, params))
                if method == "getSignatureStatuses":
                    return {"value": [None]}
                if method == "getBlockHeight":
                    return 99
                if method == "sendTransaction":
                    return sig
                raise AssertionError(method)

        broker = Broker(None, RPC(), key, None, Settings(**PILOT_LIMITS))
        self.assertEqual(
            await broker.rebroadcast(
                {"signature": sig, "wire": wire, "last_valid_height": 100}
            ),
            "sent",
        )
        self.assertEqual(
            calls[-1],
            (
                "sendTransaction",
                [wire, {"encoding": "base64", "skipPreflight": True, "maxRetries": 0}],
            ),
        )

    async def test_signed_buy_and_sell_are_durable_before_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.sqlite")
            key = Keypair()
            owner = str(key.pubkey())
            settings = Settings(**PILOT_LIMITS)
            engine = Engine(ledger, settings)
            engine.initialize(251503319, owner, "paper")
            engine.entries_enabled = True

            class RPC:
                def __init__(self):
                    self.sends = 0
                    self.receipts = {}
                    self.status_failures = 1

                async def call(self, method, params):
                    if method == "sendTransaction":
                        tx = VersionedTransaction.from_bytes(
                            base64.b64decode(params[0])
                        )
                        assert all(tx.verify_with_results())
                        sig = str(tx.signatures[0])
                        saved = ledger.load()["attempts"][sig]
                        assert saved["wire"] == params[0] and saved["resolved"] is False
                        assert (
                            params[1]["skipPreflight"] is True
                            and params[1]["maxRetries"] == 0
                        )
                        self.sends += 1
                        return sig
                    if method == "getSignatureStatuses":
                        if self.status_failures:
                            self.status_failures -= 1
                            raise RuntimeError(
                                "RPC transport failure: getSignatureStatuses"
                            )
                        return {"value": [{"confirmationStatus": "confirmed"}]}
                    raise AssertionError("Unexpected RPC method " + method)

                async def transaction(self, sig):
                    return self.receipts[sig]

            rpc = RPC()
            broker = Broker(None, rpc, key, None, settings)

            async def unsigned(p, side):
                # A disposable, unfunded signing fixture, never a real swap.
                amount = 1 if side == "buy" else 2
                msg = MessageV0.try_compile(
                    key.pubkey(),
                    [
                        transfer(
                            TransferParams(
                                from_pubkey=key.pubkey(),
                                to_pubkey=Keypair().pubkey(),
                                lamports=amount,
                            )
                        )
                    ],
                    [],
                    Hash.default(),
                )
                return {
                    "message": msg,
                    "last_valid_height": 100,
                    "quote": {"expected_output": 5000 if side == "buy" else 6000000},
                    "simulation": {"setup_lamports": 1513840 if side == "buy" else 0},
                }

            broker.build_unsigned = unsigned
            original = broker.build

            async def build(p, side):
                built = await original(p, side)
                buy = side == "buy"
                setup = 1513840 if buy else 0
                token = {
                    "owner": owner,
                    "mint": "mint",
                    "uiTokenAmount": {"amount": "5000"},
                }
                rpc.receipts[built["signature"]] = {
                    "version": 0,
                    "blockTime": int(time.time()),
                    "transaction": {
                        "message": {
                            "accountKeys": [owner, "deposit"],
                            "instructions": [],
                        }
                    },
                    "meta": {
                        "err": None,
                        "fee": 10000,
                        "preBalances": [251503319, 0 if buy else 1513840],
                        "postBalances": [
                            251503319
                            + (-5000000 - 10000 - setup if buy else 6000000 - 10000),
                            1513840,
                        ],
                        "preTokenBalances": [] if buy else [token],
                        "postTokenBalances": [token] if buy else [],
                    },
                }
                return built

            broker.build = build
            runtime = Runtime(engine, None, broker, None, None, paper=False)
            runtime.fx = 100.0
            try:
                id = engine.reserve_buy("a", "mint", 100.0, 1000.0, time.time())
                engine.state["positions"][id]["pool"] = "pool"
                await runtime.trade(id, "buy")
                self.assertEqual(engine.state["positions"][id]["state"], "OPEN")
                engine.exits(time.time(), {"mint": 1300.0})
                await runtime.trade(id, "sell")
                self.assertEqual(engine.state["positions"][id]["state"], "CLOSED")
                self.assertEqual(rpc.sends, 2)
                self.assertEqual(runtime.counts["reconciliation_rpc_errors"], 1)
                self.assertEqual(engine.state["gross_pnl_lamports"], 1000000)
                self.assertEqual(engine.state["fees_spent"], 20000)
                self.assertEqual(engine.state["setup_locked"], 1513840)
                engine.check()
            finally:
                ledger.close()


class LaunchTests(unittest.TestCase):
    def ready(self):
        return {
            "direct_pumpswap": {"unsigned_buy_sell_verified": True},
            "live_enabled": False,
            "unsigned_order_validation_verified": True,
            "current_reservation_policy_production_verified": True,
            "bounded_stop": {"offline_verified": True},
            "shared_creator_holder_fee_fix": {"live_stream_after_patch_verified": True},
        }

    def test_explicit_operator_pilot_passes_without_claiming_general_readiness(self):
        validate_launch(
            SimpleNamespace(live=True, live_pilot=True, entry_seconds=300), self.ready()
        )
        validate_launch(
            SimpleNamespace(live=True, live_pilot=True, entry_seconds=1200),
            self.ready(),
        )

    def test_general_live_still_blocked(self):
        with self.assertRaises(ValueError):
            validate_launch(
                SimpleNamespace(live=True, live_pilot=False, entry_seconds=300),
                self.ready(),
            )

    def test_missing_checks_or_unbounded_window_rejected(self):
        for seconds, ready in [(1201, self.ready()), (300, {})]:
            with self.assertRaises(ValueError):
                validate_launch(
                    SimpleNamespace(live=True, live_pilot=True, entry_seconds=seconds),
                    ready,
                )
