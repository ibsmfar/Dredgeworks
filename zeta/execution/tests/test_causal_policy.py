import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from zeta.execution.causal_policy import Pool, Policy, buy, sell
from zeta.execution.feature_fx import DailyFeatureFX
from zeta.execution.policy_adapter import PolicyAdapter
from zeta.execution.engine import Engine
from zeta.execution.ledger import Ledger
from zeta.execution.config import Settings, PILOT_LIMITS
from zeta.execution.runtime import Runtime


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Ledger(Path(self.tmp.name) / "ledger.sqlite")
        self.addCleanup(self.ledger.close)
        self.engine = Engine(self.ledger, Settings(**PILOT_LIMITS))
        self.engine.initialize(300_000_000, "test-wallet", "paper")
        self.engine.entries_enabled = True
        self.pool = Pool(10**12, 100 * 10**9, 0, 20, 5, 95, 0)
        self.broker = SimpleNamespace(policy_pool=lambda address: self.pool)
        self.adapter = PolicyAdapter(self.engine, self.broker)

    def test_pending_inventory_uses_shared_admission_rule(self):
        self.assertIsNone(self.adapter.admission("pool", "mint", 100.0, 5_000_000))
        self.engine.reserve_buy("signal", "mint", 100.0, 1.0, time.time())
        self.assertEqual(
            self.adapter.admission("pool", "mint", 100.0, 5_000_000), "coin_pending"
        )

    def test_unknown_pool_does_not_fall_back_to_mark(self):
        def missing(address):
            raise ValueError("stale")

        self.broker.policy_pool = missing
        self.assertEqual(
            self.adapter.admission("pool", "mint", 100.0, 5_000_000),
            "policy_state_or_costs_unknown",
        )

    def test_corrected_runtime_refuses_mark_fill_paper(self):
        with self.assertRaisesRegex(ValueError, "mark-fill paper"):
            Runtime(
                self.engine,
                None,
                self.broker,
                None,
                None,
                execution_policy=Policy(),
                feature_fx=lambda t: 100.0,
            )

    def test_pre_submit_recheck_rejects_deteriorated_liquidity(self):
        runtime = Runtime(
            self.engine,
            None,
            self.broker,
            None,
            None,
            paper=False,
            execution_policy=Policy(),
            feature_fx=lambda t: 100.0,
        )
        runtime.fx = 100.0
        ident = self.engine.reserve_buy("signal", "mint", 100.0, 1.0, time.time())
        p = self.engine.state["positions"][ident]
        p["pool"] = "pool"
        self.assertIsNone(runtime.buy_cancel_reason(p))
        self.pool = Pool(10**12, 10**9, 0, 20, 5, 95, 0)
        self.assertEqual(runtime.buy_cancel_reason(p), "liquidity")

    def test_corrected_policy_can_restart_with_pending_inventory_but_not_as_legacy(
        self,
    ):
        args = dict(paper=False, execution_policy=Policy(), feature_fx=lambda t: 100.0)
        Runtime(self.engine, None, self.broker, None, None, **args)
        self.engine.reserve_buy("signal", "mint", 100.0, 1.0, time.time())
        Runtime(self.engine, None, self.broker, None, None, **args)
        with self.assertRaisesRegex(ValueError, "pinned corrected"):
            Runtime(self.engine, None, self.broker, None, None, paper=False)
        with self.assertRaisesRegex(ValueError, "differs"):
            Runtime(
                self.engine,
                None,
                self.broker,
                None,
                None,
                paper=False,
                execution_policy=Policy(upper=0.3),
                feature_fx=lambda t: 100.0,
            )

    def test_quoted_loss_requests_exit_without_releasing_inventory(self):
        ident = self.engine.reserve_buy("signal", "mint", 100.0, 1.0, time.time())
        p = self.engine.state["positions"][ident]
        self.engine.prepared(ident, "buy", "sig", "", 0, {})
        self.engine.submitted("sig")
        # Deliberately poor fill compared with the current pool quote.
        self.engine.fill("sig", 1, 5_000_000, 10000, 0, time.time(), 100.0)
        p["pool"] = "pool"
        self.assertEqual(self.adapter.exits(time.time()), [ident])
        self.assertEqual(p["exit_reason"], "lower")
        self.assertEqual(p["tokens"], 1)
        self.assertEqual(p["buy_fee_lamports"], 10000)

    def test_exit_diagnostic_does_not_report_swap_average_as_net_trigger(self):
        runtime = Runtime(
            self.engine,
            None,
            self.broker,
            None,
            None,
            paper=False,
            execution_policy=Policy(),
            feature_fx=lambda t: 100.0,
        )
        ident = self.engine.reserve_buy("signal", "mint", 100.0, 1.0, time.time())
        p = self.engine.state["positions"][ident]
        self.engine.prepared(ident, "buy", "sig", "", 0, {})
        self.engine.submitted("sig")
        self.engine.fill("sig", 1, 5_000_000, 10000, 0, time.time(), 100.0)
        p["pool"] = "pool"
        runtime.market.marks["mint"] = (10**12, time.time())
        saved = []
        original = self.engine._save

        def capture(kind, data):
            saved.append((kind, data))
            return original(kind, data)

        self.engine._save = capture
        runtime.launch = lambda ident, side: None
        runtime.check_exits()
        data = next(d for k, d in saved if k == "exit_observation")
        self.assertIsNone(data["current_return"])
        self.assertEqual(data["trigger_basis"], "net_liquidation_quote")
        self.assertEqual(p["exit_reason"], "lower")


class FXTests(unittest.TestCase):
    def test_pre_day_fx_and_future_candle_rejection(self):
        day = "2026-08-23"
        midnight = datetime(2026, 8, 23, tzinfo=ZoneInfo("America/Toronto")).timestamp()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ("fx_" + day + ".json")
            data = dict(
                day=day,
                quote_asset="SOL",
                usd_per_quote=93.69,
                available_at_epoch=midnight,
                candle=dict(
                    start_epoch=midnight - 60, close_usd=93.69, forward_filled=False
                ),
            )
            p.write_text(json.dumps(data))
            self.assertEqual(DailyFeatureFX(tmp)(midnight + 3600), 93.69)
            data["available_at_epoch"] += 60
            data["candle"]["start_epoch"] += 60
            p.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                DailyFeatureFX(tmp)(midnight + 3600)

    def test_market_uses_frozen_feature_fx_and_missing_reference_disables_entries(self):
        from test_market import transaction, migration, buy, POOL
        from zeta.execution.market import Market, PUMP, PROGRAM

        now = int(time.time())
        tx = transaction(
            "fx", [(PUMP, migration(start=now - 1)), (PROGRAM, buy(timestamp=now))]
        )
        market = Market(feature_fx=lambda t: 50.0)
        market.consume(tx, 10, 100.0, now, 1)
        self.assertEqual(market.coins[POOL]["features"].fx, 50.0)

        def missing(t):
            raise FileNotFoundError()

        market = Market(feature_fx=missing)
        self.assertEqual(market.consume(tx, 10, 100.0, now, 1), [])
        self.assertFalse(market.coins[POOL]["eligible"])


class BuilderParityTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_policy_quotes_match_prepared_builder_without_rpc(self):
        from test_prepared_pumpswap import PreparedTests
        from zeta.execution.direct_pumpswap import quote

        fixture = PreparedTests()
        fixture.setUp()
        await fixture.ready()
        fixture.rpc.calls.clear()
        pool = fixture.b.policy_pool(fixture.p["pool"])
        tokens, _, _ = buy(pool, fixture.p["cost_lamports"])
        self.assertEqual(tokens, fixture.fixture["expected_output"])
        c = fixture.b.prepared_pools[fixture.p["pool"]]
        self.assertEqual(
            sell(pool, tokens)[0],
            quote(
                c["pool"],
                c["g"],
                c["f"],
                c["base"],
                c["physical"],
                c["supply"],
                tokens,
                "sell",
            ),
        )
        self.assertEqual(fixture.rpc.calls, [])
        c["market_at"] -= 2
        with self.assertRaises(ValueError):
            fixture.b.policy_pool(fixture.p["pool"])
