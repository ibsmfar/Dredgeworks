import asyncio, copy, json, queue, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from zeta.execution.shadow import (
    Book,
    CAPS,
    FEE,
    SETUP,
    VOLUME_SETUP,
    work,
    calibration,
)
from zeta.execution.direct_pumpswap import (
    decode,
    token,
    mint_supply,
    GLOBAL,
    FEES,
    PROGRAM,
    FEE_PROGRAM,
    WSOL,
    TOKEN,
)


class ShadowTests(unittest.TestCase):
    def setUp(self):
        f = json.loads(
            (Path(__file__).parent / "fixtures/direct_pumpswap.json").read_text()
        )
        self.accounts = f["accounts"]
        self.pool = f["position"]["pool"]
        self.mint = f["position"]["mint"]
        a = self.accounts
        p = decode(a[self.pool], "Pool", PROGRAM)
        self.pricing = [
            p,
            decode(a[GLOBAL], "GlobalConfig", PROGRAM),
            decode(a[FEES], "FeeConfig", FEE_PROGRAM),
            token(
                a[p["pool_base_token_account"]],
                p["base_mint"],
                self.pool,
                a[p["base_mint"]]["owner"],
            ),
            token(a[p["pool_quote_token_account"]], WSOL, self.pool, TOKEN),
            mint_supply(a[p["base_mint"]]),
        ]
        self.delays = {"build_seconds": 0.1, "buy": [0.2], "sell": [0.2]}
        self.b = Book(5, 100, 10, self.delays)

    def signal(self, b=None, i=0, mint=None):
        b = b or self.b
        b.signal(
            {
                "signal": str(i),
                "mint": mint or self.mint,
                "pool": self.pool,
                "at": 0,
                "fx": 100,
            },
            0,
        )

    def step(self, t, b=None, marks=None, fresh=True):
        (b or self.b).step(
            t,
            marks or {},
            {self.pool: {"at": t if fresh else -100, "pricing": self.pricing}},
            100,
        )

    def enter(self):
        self.signal()
        self.step(0)
        self.step(0.11)
        self.step(0.32)
        return self.b.active()[0]

    def test_other_owned_lot_can_build_while_sell_pending(self):
        p = self.enter()
        second = copy.deepcopy(p)
        second.update(id=p["id"] + 100, state="exit", trigger_at=0.4)
        self.b.s["lots"][str(second["id"])] = second
        p.update(state="sell_pending", due=100)
        self.step(0.5)
        self.assertEqual(second["state"], "sell_build")

    def test_all_ten_same_coin_exits_start_together(self):
        p = self.enter()
        for i in range(2, 11):
            q = copy.deepcopy(p)
            q.update(id=i)
            self.b.s["lots"][str(i)] = q
        for q in self.b.active():
            q.update(state="exit", trigger_at=0.4)
        self.step(0.5)
        self.assertEqual([q["state"] for q in self.b.active()], ["sell_build"] * 10)
        self.assertEqual({q["due"] for q in self.b.active()}, {0.6})

    def test_caps_include_pending_cash_reservations(self):
        for cap in CAPS:
            b = Book(cap, 100, 10, self.delays)
            for i in range(205):
                self.signal(b, i)
            self.assertEqual(len(b.active()), cap * 2)
            self.assertEqual(b.s["cash"], b.s["initial_cash"] - cap * 10_000_000)

    def test_common_latency_sample_across_caps(self):
        self.assertEqual(
            self.b.latency({"signal": "a"}, "buy"),
            Book(100, 100, 10, self.delays).latency({"signal": "a"}, "buy"),
        )

    def test_no_stale_price_fill(self):
        self.signal()
        self.step(0)
        self.step(0.11)
        self.step(0.32, fresh=False)
        self.assertEqual(self.b.active()[0]["state"], "buy_pending")

    def test_timeout_drains_after_deadline_and_accounts_exactly(self):
        p = self.enter()
        self.assertEqual(p["state"], "open")
        self.step(11)
        self.assertFalse(self.b.s["complete"])
        self.step(301)
        self.step(301.11)
        self.step(301.32)
        self.assertTrue(self.b.s["complete"])
        self.assertEqual(p["reason"], "timeout")
        self.assertEqual(self.b.s["fees"], 2 * FEE)
        self.assertEqual(self.b.s["deposits"], SETUP + VOLUME_SETUP)
        summary = self.b.summary(301.32, {})
        self.assertAlmostEqual(
            summary["equity_sol"]
            - (self.b.s["initial_cash"] + self.b.s["initial_fee_cash"]) / 1e9,
            summary["net_realized_sol"],
        )

    def test_entry_slippage_charges_attempt_without_fake_tokens(self):
        self.signal()
        self.step(0)
        self.step(0.11)
        self.pricing[3] //= 2
        self.step(0.32)
        self.assertFalse(self.b.active())
        self.assertEqual(self.b.s["fees"], FEE)
        self.assertEqual(self.b.s["deposits"], 0)

    def test_same_mint_exit_blocks_only_same_mint(self):
        p = self.enter()
        p["state"] = "exit"
        self.signal(i=1)
        self.signal(i=2, mint="other")
        self.assertEqual(self.b.s["skips"]["exit_priority"], 1)
        self.assertEqual(len(self.b.active()), 2)

    def test_concurrent_entries_do_not_double_charge_volume(self):
        self.signal(i=1)
        self.signal(i=2, mint="other")
        self.step(0)
        self.step(0.11)
        self.step(0.32)
        self.assertEqual(self.b.s["deposits"], 2 * SETUP + VOLUME_SETUP)

    def test_own_impact_reduces_next_buy_output(self):
        p = self.enter()
        snap = {"pricing": self.pricing}
        noimpact = Book(5, 100, 10, self.delays)
        self.assertLess(
            self.b.estimate(p, "buy", snap), noimpact.estimate(p, "buy", snap)
        )

    def test_calibration_captures_measured_builds(self):
        db = Path(__file__).resolve().parents[1] / "runtime/live/ledger.sqlite"
        if not db.exists():
            self.skipTest("local live ledger not checked into git")
        d = calibration()
        self.assertGreaterEqual(len(d["buy"]), 1)
        self.assertGreaterEqual(len(d["sell"]), 1)
        self.assertGreaterEqual(len(d["build_by_side"]["buy"]), len(d["buy"]))
        self.assertTrue(
            all(v > 0 for side in ("buy", "sell") for v in d["build_by_side"][side])
        )
        self.assertLess(d["source"]["first_event"], d["source"]["last_event"])


class ShadowIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_child_writes_final_snapshots_and_no_transactions(self):
        inbox = queue.Queue()
        now = time.time()
        inbox.put(
            {
                "kind": "signal",
                "signal": "s",
                "mint": "m",
                "pool": "p",
                "at": now - 2,
                "fx": 100,
            }
        )
        calls = []

        class RPC:
            def __init__(self, *args):
                pass

            async def call(self, method, params):
                calls.append(method)
                return {"value": [None] * len(params[0])}

        with (
            tempfile.TemporaryDirectory() as temp,
            patch("zeta.execution.transport.RPC", RPC),
        ):
            folder = Path(temp)
            await asyncio.wait_for(
                work(
                    folder,
                    now + 0.1,
                    100,
                    "unused-test-key",
                    {"build_seconds": 0.1, "buy": [0.2], "sell": [0.2]},
                    inbox,
                ),
                2,
            )
            self.assertTrue((folder / "COMPLETE.json").exists())
            report = json.loads((folder / "comparison.json").read_text())
            self.assertEqual(len(report["caps"]), 7)
            self.assertTrue(all(x["complete"] for x in report["caps"]))
            self.assertTrue(all(m == "getMultipleAccounts" for m in calls))

    async def test_spawned_process_finishes_without_wallet_or_network(self):
        from zeta.execution.shadow import ShadowProcess

        db = Path(__file__).resolve().parents[1] / "runtime/live/ledger.sqlite"
        fallback = lambda: {"build_seconds": 0.1, "buy": [0.2], "sell": [0.2]}
        with tempfile.TemporaryDirectory() as temp:
            if db.exists():
                process = ShadowProcess(temp, time.time() + 0.1, 100, "unused-test-key")
            else:
                with patch("zeta.execution.shadow.calibration", fallback):
                    process = ShadowProcess(
                        temp, time.time() + 0.1, 100, "unused-test-key"
                    )
            try:
                for _ in range(40):
                    if process.complete():
                        break
                    await asyncio.sleep(0.05)
                self.assertTrue((Path(temp) / "COMPLETE.json").exists())
                self.assertFalse(process.failed)
            finally:
                await process.finish()
