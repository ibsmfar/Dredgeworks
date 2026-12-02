"""Async runtime. Feed consumption does not await quote/submission workers.

No archival writer. Own-order journaling is synchronous and durable before sends.
Paper mode uses observed marks and is explicitly not an execution estimate.
"""

import asyncio, time, json, math
from contextlib import asynccontextmanager
from collections import defaultdict, Counter, deque
from .engine import OPEN, JournalFailure
from .market import Market, MarketDataError, PROGRAM, MIGRATION
from .activation import activated_stream
from .broker import actual_fill, BuildError
from .diagnostics import diagnostic
from .config import PILOT_MAX_ENTRY_SECONDS


class ExitPriorityWorkers:
    """Bound build/send work, preferring queued exits; receipts hold no slot."""

    def __init__(self, limit=2):
        self.limit = limit
        self.active = 0
        self.exits = 0
        self.changed = asyncio.Condition()

    @asynccontextmanager
    async def slot(self, side):
        async with self.changed:
            if side == "sell":
                self.exits += 1
            try:
                await self.changed.wait_for(
                    lambda: (
                        self.active < self.limit and (side == "sell" or self.exits == 0)
                    )
                )
                self.active += 1
            finally:
                if side == "sell":
                    self.exits -= 1
                self.changed.notify_all()
        try:
            yield
        finally:
            async with self.changed:
                self.active -= 1
                self.changed.notify_all()


class Runtime:
    def __init__(
        self,
        engine,
        model,
        broker,
        session,
        key,
        paper=True,
        paper_costs=False,
        execution_policy=None,
        feature_fx=None,
    ):
        self.engine, self.model, self.broker, self.session, self.key, self.paper = (
            engine,
            model,
            broker,
            session,
            key,
            paper,
        )
        self.market = Market()
        self.fx = None
        self.fx_at = 0
        self.tasks = {}
        self.mint_locks = defaultdict(asyncio.Lock)
        self.mint_workers = defaultdict(lambda: ExitPriorityWorkers(1))
        self.last_exit_marks = {}
        self.exit_marks = {}
        self.exit_feed_metrics = {}
        self.paper_costs = paper_costs
        self.shadow = None
        self.feed_metrics = {}
        self.feed_gap_pending = False
        self.running = True
        self.sequence = 0
        self.worker_limit = ExitPriorityWorkers()
        self.counts = Counter()
        self.latencies = deque(maxlen=10000)
        self.policy_adapter = None
        if execution_policy is None and engine.state.get("execution_policy"):
            raise ValueError("Ledger requires its pinned corrected execution policy")
        if execution_policy is not None:
            if paper or feature_fx is None or not hasattr(broker, "policy_pool"):
                raise ValueError(
                    "Corrected policy needs pool quotes and fixed daily feature FX; mark-fill paper is unsupported"
                )
            if engine.settings.max_fee_lamports is None:
                raise ValueError("Corrected policy requires an explicit fee allowance")
            from dataclasses import asdict

            identity = {
                "schema": "causal_v1_net_liquidation",
                "policy": asdict(execution_policy),
                "feature_fx": "pre_day_Toronto_SOL_USD",
            }
            prior = engine.state.get("execution_policy")
            if prior is not None and prior != identity:
                raise ValueError("Corrected policy differs from pinned ledger policy")
            if prior is None:
                if any(p["state"] in OPEN for p in engine.state["positions"].values()):
                    raise ValueError(
                        "Policy migration requires a flat, reconciled starting ledger"
                    )
                engine.state["execution_policy"] = identity
                engine._save("execution_policy_pinned", identity)
            from .policy_adapter import PolicyAdapter

            self.policy_adapter = PolicyAdapter(engine, broker, execution_policy)
            self.market = Market(feature_fx=feature_fx)

    def entry_window_expired(self):
        deadline = self.engine.state.get("entry_deadline")
        return self.engine.state.get("entry_window_closed", False) or (
            deadline is not None and time.time() >= deadline
        )

    def close_entry_window(self):
        self.engine.entries_enabled = False
        if not self.engine.state.get("entry_window_closed"):
            self.engine.state["entry_window_closed"] = True
            self.engine._save("entry_window_closed", {"at": time.time()})

    async def drain(self):
        # Timers, feed, and receipt workers stay alive until inventory and
        # uncertain attempts are resolved. Never manufacture closing fills.
        while True:
            for p in self.engine.state["positions"].values():
                if p["state"] == "BUY_RESERVED" and p["id"] not in self.tasks:
                    self.engine.cancel_unsent(p["id"], "restart_or_orphan")
            if not any(
                p["state"] in OPEN for p in self.engine.state["positions"].values()
            ) and not any(
                not a["resolved"] for a in self.engine.state["attempts"].values()
            ):
                if self.shadow and not self.shadow.complete():
                    await asyncio.sleep(0.25)
                    continue
                self.engine._save("drain_complete", {"at": time.time()})
                return
            for sig, a in list(self.engine.state["attempts"].items()):
                if not a["resolved"] and a["position"] not in self.tasks:
                    await self.reconcile_one(sig)
            await asyncio.sleep(0.25)

    def launch(self, id, side):
        if id in self.tasks:
            return
        p = self.engine.state["positions"][id]
        if (
            side == "sell"
            and hasattr(self.broker, "exit_ready")
            and not self.broker.exit_ready(p)
        ):
            self.counts["exit_preparation_wait_checks"] += 1
            return  # Timer checks again in 50ms; no two-second cold-start retry.
        if side == "sell" and time.time() < p.get("next_exit_attempt", 0):
            return
        if side == "sell":
            p["next_exit_attempt"] = time.time() + (
                0.05 if getattr(self.broker, "independent_dispatch", False) else 2
            )
        task = asyncio.create_task(self.trade(id, side))
        self.tasks[id] = task

        def done(t):
            self.tasks.pop(id, None)
            if t.cancelled():
                return
            if t.exception() is not None:
                self.engine.entries_enabled = False
                self.engine._save(
                    "worker_error",
                    {"position": id, "side": side, **diagnostic(t.exception())},
                )
                self.engine.alert("worker_failure_" + type(t.exception()).__name__)

        task.add_done_callback(done)

    @asynccontextmanager
    async def buy_confirmation_lane(self, mint, side):
        # Only other buys wait for an uncertain buy. Held lots remain sellable.
        if side == "buy" and not getattr(self.broker, "independent_dispatch", False):
            async with self.mint_locks[mint]:
                yield
        else:
            yield

    @asynccontextmanager
    async def dispatch_slot(self, mint, side):
        # Every reserved sell gets its own build/send task. No application-level
        # global or mint semaphore may make an owned lot wait for another order.
        if side == "sell" or getattr(self.broker, "independent_dispatch", False):
            yield
        else:
            async with self.mint_workers[mint].slot(side), self.worker_limit.slot(side):
                yield

    async def trade(self, id, side):
        p = self.engine.state["positions"][id]
        # Entry admission is bounded; each owned lot exits independently.
        queued = time.time()
        async with self.buy_confirmation_lane(p["mint"], side):
            async with self.dispatch_slot(p["mint"], side):
                self.engine._save(
                    "worker_started",
                    {
                        "position": id,
                        "side": side,
                        "queue_seconds": time.time() - queued,
                    },
                )
                if side == "buy":
                    reason = self.buy_cancel_reason(p)
                    if reason:
                        self.engine.cancel_unsent(id, reason)
                        return
                if side == "sell" and not self.engine.reserve_exit_fee(id):
                    return
                if self.paper:
                    mark = self.market.marks.get(p["mint"])
                    if not mark:
                        if side == "buy":
                            self.engine.cancel_unsent(id, "missing_or_stale_mark")
                        return
                    # A timer can require an exit during silence, but a stale mark
                    # is not evidence that a paper sale could be filled now.
                    if time.time() - mark[1] > 2:
                        if side == "buy":
                            self.engine.cancel_unsent(id, "missing_or_stale_mark")
                        return
                    if side == "buy" and (
                        self.entry_window_expired()
                        or time.time() - p["signal_received_at"]
                        > self.engine.settings.max_signal_age_seconds
                    ):
                        self.engine.cancel_unsent(
                            id, self.buy_cancel_reason(p) or "stale_signal"
                        )
                        return
                    tokens = (
                        max(1, int(p["cost_lamports"] / mark[0]))
                        if side == "buy"
                        else p["tokens"]
                    )
                    quote = (
                        p["cost_lamports"] if side == "buy" else int(tokens * mark[0])
                    )
                    fee = (
                        (self.engine.settings.max_fee_lamports or 0)
                        if self.paper_costs
                        else 0
                    )
                    first_mint = not any(
                        x["mint"] == p["mint"] and x.get("entry_at") is not None
                        for x in self.engine.state["positions"].values()
                    )
                    setup = (
                        (self.engine.settings.max_setup_lamports or 0)
                        if self.paper_costs and side == "buy" and first_mint
                        else 0
                    )
                    if not self.engine.reserve_costs(id, setup, side):
                        if side == "buy":
                            self.engine.cancel_unsent(id, "cost_reservation")
                        return
                    self.sequence += 1
                    sig = "paper-" + str(time.time_ns()) + "-" + str(self.sequence)
                    self.engine.prepared(id, side, sig, "", 0, {"paper_mark": mark[0]})
                    self.engine.submitted(sig)
                    self.engine.fill(
                        sig,
                        tokens,
                        quote,
                        fee,
                        setup,
                        time.time(),
                        self.fx,
                        {
                            "paper": True,
                            "cost_scenario": self.paper_costs,
                            "mark_age_seconds": time.time() - mark[1],
                        },
                    )
                    return
                started = time.time()
                try:
                    built = await self.broker.build(p, side)
                except Exception as error:
                    self.record_error("build", id, side, error, started)
                    if side == "buy":
                        self.engine.cancel_unsent(id, "build_failed")
                    else:
                        self.engine.alert("exit_build_failed")
                    return
                build_seconds = time.time() - started
                self.engine._save(
                    "build_completed",
                    {"position": id, "side": side, "seconds": build_seconds},
                )
                if side == "buy":
                    reason = self.buy_cancel_reason(p)
                    if reason:
                        self.engine.cancel_unsent(id, reason)
                        return
                costs = built.get("costs", built.get("simulation", {}))
                if not self.engine.reserve_costs(
                    id, costs.get("setup_lamports", 0), side
                ):
                    if side == "buy":
                        self.engine.cancel_unsent(id, "cost_reservation")
                    return
                self.engine.prepared(
                    id,
                    side,
                    built["signature"],
                    built["wire"],
                    built["last_valid_height"],
                    built["quote"],
                )
                try:
                    send_started = time.time()
                    returned = await self.broker.submit(built["wire"])
                    accepted_at = time.time()
                    if returned != built["signature"]:
                        raise ValueError("Signature mismatch")
                    self.engine.submitted(returned)
                    trigger = (
                        p["signal_received_at"]
                        if side == "buy"
                        else p["exit_triggered_at"]
                    )
                    self.engine._save(
                        "dispatch_latency",
                        {
                            "position": id,
                            "side": side,
                            "trigger_to_send_seconds": send_started - trigger,
                            "trigger_to_rpc_acceptance_seconds": accepted_at - trigger,
                            "submit_rpc_seconds": accepted_at - send_started,
                            "local_build_sign_seconds": build_seconds,
                            "path": built["quote"].get("source"),
                        },
                    )
                except JournalFailure:
                    raise
                except Exception as error:
                    self.record_error("submit", id, side, error)
                    self.engine.unknown(built["signature"])
            # Keep this lot reserved until resolved; other owned lots can exit now.
            while (
                self.running
                and not self.engine.state["attempts"][built["signature"]]["resolved"]
            ):
                await self.reconcile_one(built["signature"])
                await asyncio.sleep(0.25)

    def buy_cancel_reason(self, p):
        if self.entry_window_expired():
            return "entry_window_closed"
        if (
            time.time() - p["signal_received_at"]
            > self.engine.settings.max_signal_age_seconds
        ):
            return "stale_signal"
        if any(
            x["mint"] == p["mint"]
            and x["state"]
            in ("EXIT_REQUIRED", "SELL_RESERVED", "SELL_SUBMITTED", "SELL_UNKNOWN")
            for x in self.engine.state["positions"].values()
        ):
            return "same_mint_exit_priority"
        if self.policy_adapter:
            return self.policy_adapter.admission(
                p["pool"], p["mint"], self.fx, p["cost_lamports"], exclude=p["id"]
            )
        return None

    def record_error(self, stage, id, side, error, started=None):
        data = {
            "position": id,
            "side": side,
            "stage": getattr(error, "stage", stage),
            "error_type": getattr(error, "error_type", type(error).__name__),
            **diagnostic(error),
        }
        if isinstance(error, BuildError):
            data.update(
                reason=error.reason,
                http_status=error.http_status,
                instruction_error=error.instruction_error,
            )
        if started is not None:
            data["seconds"] = time.time() - started
        # Do not record str(error): third-party exceptions can contain URLs/keys.
        self.engine._save("order_error", data)

    async def rebroadcast_pending(self, a):
        now = time.time()
        if a["side"] != "sell" or not hasattr(self.broker, "rebroadcast"):
            return
        if (
            now
            - a.get("last_rebroadcast_at", a.get("submitted_at") or a["prepared_at"])
            < 2
        ):
            return
        a["last_rebroadcast_at"] = now
        self.engine._save("rebroadcast_attempt", {"signature": a["signature"]})
        try:
            outcome = await self.broker.rebroadcast(a)
        except Exception as error:
            self.record_error("rebroadcast", a["position"], a["side"], error)
            return
        self.engine._save(
            "rebroadcast_result", {"signature": a["signature"], "outcome": outcome}
        )

    async def reconcile_one(self, sig):
        a = self.engine.state["attempts"][sig]
        if a["resolved"]:
            return
        try:
            kind, tx = await self.broker.resolve(a)
        except RuntimeError:
            self.counts["reconciliation_rpc_errors"] += 1
            return  # Keep inventory/reservations and retry; never resubmit on uncertainty.
        if kind == "unknown":
            await self.rebroadcast_pending(a)
            return
        if kind == "expired":
            self.engine.failed(sig, proven=True)
            return
        p = self.engine.state["positions"][a["position"]]
        f = actual_fill(tx, self.engine.state["wallet"], p["mint"], a["side"])
        if f["failed"]:
            self.engine.failed(sig, fee=f["fee"], proven=True)
            return
        observed = time.time()
        quote = a["quote"]
        actual = f["tokens"] if a["side"] == "buy" else f["quote_lamports"]
        m = {
            "quote_to_fill_slippage_bps": 10000
            * (1 - actual / quote["expected_output"])
            if quote["expected_output"]
            else None,
            "submitted_to_observed_seconds": observed - a["submitted_at"]
            if a["submitted_at"]
            else None,
            "fill_observed_at": observed,
            "chain_block_time": f["at"],
            "trigger_to_observed_seconds": observed
            - (
                p["signal_received_at"]
                if a["side"] == "buy"
                else p["exit_triggered_at"]
            ),
            "signal_to_fill_price_change_bps": 10000
            * ((f["quote_lamports"] / f["tokens"]) / p["signal_price"] - 1)
            if a["side"] == "buy"
            else None,
        }
        # Observe landing time locally; chain blockTime is only whole-second precision.
        landed = float(f["at"]) if f["at"] is not None else observed
        self.engine.fill(
            sig,
            f["tokens"],
            f["quote_lamports"],
            f["fee"],
            f["setup"],
            landed,
            self.fx,
            m,
        )
        if hasattr(self.broker, "observe_fill"):
            self.broker.observe_fill(p, a["side"])

    async def recover(self):
        # Positions survive process restart even though feature histories do not.
        # Restore exit-only pool watches; never invent a fresh entry history.
        for p in self.engine.state["positions"].values():
            if p["state"] in OPEN and p.get("tokens", 0) > 0:
                if not p.get("pool"):
                    raise RuntimeError(
                        "Open position lacks pool identity; reconcile before restart"
                    )
                self.market.coins.setdefault(
                    p["pool"],
                    {
                        "mint": p["mint"],
                        "pool": p["pool"],
                        "quote": "So11111111111111111111111111111111111111112",
                        "start": p["entry_at"],
                        "eligible": False,
                        "features": None,
                        "first": False,
                        "last_order": None,
                    },
                )
        if self.paper:
            for p in self.engine.state["positions"].values():
                if p["state"] == "BUY_RESERVED":
                    self.engine.cancel_unsent(p["id"], "restart_or_orphan")
            return
        for p in self.engine.state["positions"].values():
            if p["state"] == "BUY_RESERVED":
                self.engine.cancel_unsent(p["id"], "restart_or_orphan")
        for sig, a in list(self.engine.state["attempts"].items()):
            if not a["resolved"]:
                await self.reconcile_one(sig)
        if any(not a["resolved"] for a in self.engine.state["attempts"].values()):
            raise RuntimeError(
                "Pending transaction still unknown; recovery must continue before entries"
            )
        # Verify token holdings cover recorded lots; reject unexplained balances.
        actual = {}
        for program in (
            "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
        ):
            result = await self.broker.rpc.call(
                "getTokenAccountsByOwner",
                [
                    self.engine.state["wallet"],
                    {"programId": program},
                    {"encoding": "jsonParsed", "commitment": "confirmed"},
                ],
            )
            for v in result["value"]:
                info = v["account"]["data"]["parsed"]["info"]
                actual[info["mint"]] = actual.get(info["mint"], 0) + int(
                    info["tokenAmount"]["amount"]
                )
        expected = {}
        for p in self.engine.state["positions"].values():
            if p["state"] in OPEN:
                expected[p["mint"]] = expected.get(p["mint"], 0) + p["tokens"]
        if {k: v for k, v in actual.items() if v} != {
            k: v for k, v in expected.items() if v
        }:
            raise RuntimeError(
                "Wallet inventory differs from ledger; reconcile before entries"
            )
        balance = (
            await self.broker.rpc.call(
                "getBalance", [self.engine.state["wallet"], {"commitment": "confirmed"}]
            )
        )["value"]
        floor = (
            self.engine.state["protected_lamports"]
            + self.engine.state["cash"]
            + self.engine.state["fees_available"]
            + self.engine.state["fees_reserved"]
            - self.engine.state.get("fee_deficit_lamports", 0)
        )
        if balance < floor:
            raise RuntimeError(
                "Wallet SOL below accounted funds; reconcile before entries"
            )

    async def price_loop(self):
        while self.running:
            try:
                self.fx = await self.broker.fx()
                self.fx_at = time.time()
            except Exception:
                self.engine.alert("fx_unavailable")
            await asyncio.sleep(15)

    def check_exits(self):
        now = time.time()
        observations = dict(self.market.marks)
        for mint, value in self.exit_marks.items():
            if mint not in observations or value[1] >= observations[mint][1]:
                observations[mint] = value
        marks = {mint: p for mint, (p, at) in observations.items() if 0 <= now - at < 2}
        due = (
            self.policy_adapter.exits(now)
            if self.policy_adapter
            else self.engine.exits(now, marks)
        )
        for id in due:
            p = self.engine.state["positions"][id]
            if not p.get("exit_observation_recorded"):
                current = observations.get(p["mint"])
                previous = self.last_exit_marks.get(p["mint"])
                p["exit_observation_recorded"] = True
                self.engine._save(
                    "exit_observation",
                    {
                        "position": id,
                        "at": now,
                        "reason": p["exit_reason"],
                        "current_mark": current,
                        "previous_mark": previous,
                        "entry_price": p["entry_price"],
                        "current_return": current[0] / p["entry_price"] - 1
                        if current and not self.policy_adapter
                        else None,
                        "previous_return": previous[0] / p["entry_price"] - 1
                        if previous and not self.policy_adapter
                        else None,
                        "trigger_basis": "net_liquidation_quote"
                        if self.policy_adapter
                        else "legacy_swap_average",
                        "feed_gap_count": self.market.gaps,
                    },
                )
            self.launch(id, "sell")
        for mint in {
            p["mint"]
            for p in self.engine.state["positions"].values()
            if p["state"] in OPEN
        }:
            value = observations.get(mint)
            if value and now - value[1] < 2:
                self.last_exit_marks[mint] = value

    async def timer_loop(self):
        while self.running:
            self.market.expire(
                time.time(),
                [
                    p["mint"]
                    for p in self.engine.state["positions"].values()
                    if p["state"] in OPEN
                ],
            )
            self.check_exits()
            await asyncio.sleep(0.05)

    def process_event(self, event):
        now = time.time()
        started = time.perf_counter()
        if self.fx is None:
            self.market.disconnected()
            self.counts["missing_fx"] += 1
            return
        if "_zeta_activation_history" in event:
            pool = event["_zeta_pool"]
            old = self.market.coins.get(pool)
            if old is None or not old.get("activation_gap"):
                return
            rebuilt = Market(feature_fx=self.market.feature_fx)
            try:
                for item in event["_zeta_activation_history"]:
                    rebuilt.consume(
                        item["transaction"],
                        item["slot"],
                        old.get("activation_fx", self.fx),
                        now,
                        item.get("transactionIndex"),
                        pool_scope=pool,
                    )
                coin = rebuilt.coins.get(pool)
                if coin is None or not coin["eligible"]:
                    raise MarketDataError("Catch-up coin remains ineligible")
            except (MarketDataError, ValueError, KeyError, OverflowError):
                self.counts["activation_replay_failures"] += 1
                return
            # Commit complete state together. Historical marks cannot fill an order.
            coin["activation_gap"] = False
            self.market.coins[pool] = coin
            self.market.seen.update(rebuilt.seen)
            while len(self.market.seen) > 100_000:
                self.market.seen.popitem(last=False)
            self.counts["activation_replays_completed"] += 1
            self.counts["activation_feature_updates"] += rebuilt.counts[
                "feature_updates"
            ]
            return  # No retrospective predictions, buys, or exits.
        try:
            signals = self.market.consume(
                event["transaction"],
                event["slot"],
                self.fx,
                now,
                event.get("transactionIndex"),
                event.get("_zeta_pool"),
            )
        except MarketDataError:
            self.counts["market_data_errors"] += 1
            signals = []
        if hasattr(self.broker, "observe_transaction"):
            try:
                self.broker.observe_transaction(event)
            except (ValueError, KeyError, TypeError, IndexError):
                self.counts["prepared_state_decode_errors"] += 1
        gaps = set(event.get("_zeta_activation_gap_pools", []))
        for pool in gaps:
            if pool in self.market.coins:
                self.market.coins[pool]["eligible"] = False
                self.market.coins[pool]["activation_gap"] = True
                self.market.coins[pool]["activation_fx"] = self.fx
                self.counts["activation_gaps"] += 1
        if gaps:
            signals = [s for s in signals if s.get("pool") not in gaps]
        if self.shadow:
            marks = {m: v for m, v in self.market.marks.items() if 0 <= now - v[1] < 2}
            if marks:
                self.shadow.publish("marks", marks=marks, fx=self.fx)
        self.check_exits()
        chain_at = event["transaction"].get("blockTime")
        if chain_at is None:
            from .pump_events import transaction_events

            timestamps = [
                e.get("timestamp")
                for e in transaction_events(event["transaction"])
                if isinstance(e.get("timestamp"), (int, float))
            ]
            chain_at = max(timestamps) if timestamps else None
        received = event.get("_zeta_received_at", now)
        self.counts["max_receive_to_processing_seconds"] = max(
            self.counts.get("max_receive_to_processing_seconds", 0), now - received
        )
        chain_age = now - chain_at if isinstance(chain_at, (int, float)) else None
        if chain_age is not None:
            self.counts["max_chain_to_processing_seconds"] = max(
                self.counts.get("max_chain_to_processing_seconds", 0), chain_age
            )
        if chain_age is None or chain_age > 2 or chain_age < -2:
            self.counts["stale_chain_signal_batches"] += bool(signals)
            return
        feature_at = time.time()
        for signal in signals:
            p = self.model.predict(signal["row"])
            predicted_at = time.time()
            self.counts["predictions"] += 1
            if p < self.model.cutoff:
                continue
            self.counts["positive_signals"] += 1
            if now - self.fx_at > 30:
                self.counts["stale_fx_entry_skips"] += 1
                continue
            if self.policy_adapter:
                reason = self.policy_adapter.admission(
                    signal["pool"],
                    signal["mint"],
                    self.fx,
                    int(self.engine.settings.position_usd / self.fx * 1e9),
                )
                if reason:
                    self.counts["policy_skip_" + reason] += 1
                    continue
            if self.shadow and self.feed_gap_pending:
                self.shadow.publish("resume")
                self.feed_gap_pending = False
                self.engine._save(
                    "paper_feed_resumed",
                    {"at": time.time(), "policy": "eligible_fresh_model_signal"},
                )
            if self.shadow:
                self.shadow.publish(
                    "signal",
                    signal=signal["signal"],
                    mint=signal["mint"],
                    pool=signal["pool"],
                    at=now,
                    fx=self.fx,
                )
            id = self.engine.reserve_buy(
                signal["signal"], signal["mint"], self.fx, signal["price"], now
            )
            if id:
                self.engine.state["positions"][id]["pool"] = signal["pool"]
                self.engine.state["positions"][id]["probability"] = p
                self.engine._save(
                    "prediction",
                    {
                        "position": id,
                        "probability": p,
                        "received_at": now,
                        "feature_at": feature_at,
                        "predicted_at": predicted_at,
                        "chain_at": chain_at,
                        "chain_age_seconds": chain_age,
                        "transport_received_at": received,
                    },
                )
                self.launch(id, "buy")
                self.counts["entries_accepted"] += 1
        self.latencies.append(time.perf_counter() - started)
        self.counts["max_pending_workers"] = max(
            self.counts["max_pending_workers"], len(self.tasks)
        )

    async def health_loop(self):
        while self.running:
            await asyncio.sleep(15)
            self.engine._save(
                "runtime_health",
                {
                    "at": time.time(),
                    "runtime": dict(self.counts),
                    "journal": dict(self.engine.ledger.metrics),
                    "held_feed": {
                        k: v
                        for k, v in self.exit_feed_metrics.items()
                        if type(v) in (int, float)
                    },
                    "prepared_orders": dict(getattr(self.broker, "metrics", {})),
                },
            )

    def prepared_error(self, error):
        self.counts["prepared_refresh_errors"] += 1
        if time.time() - getattr(self, "last_prepared_error", 0) > 15:
            self.last_prepared_error = time.time()
            self.engine._save(
                "prepared_refresh_error", {"at": time.time(), **diagnostic(error)}
            )

    async def held_price_loop(self):
        """Independent subscription for owned pools; no model or entry journaling."""
        from .transport import targeted_stream
        from .market import WSOL

        market = Market()

        def watched():
            positions = [
                p
                for p in self.engine.state["positions"].values()
                if p["state"] in OPEN and p.get("tokens", 0) > 0 and p.get("pool")
            ]
            pools = {p["pool"] for p in positions}
            market.coins = {
                pool: c for pool, c in market.coins.items() if pool in pools
            }
            for p in positions:
                market.coins.setdefault(
                    p["pool"],
                    {
                        "mint": p["mint"],
                        "pool": p["pool"],
                        "quote": WSOL,
                        "start": p["entry_at"],
                        "eligible": False,
                        "features": None,
                        "first": False,
                        "last_order": None,
                    },
                )
            return market.coins

        while self.running:
            if not watched():
                await asyncio.sleep(0.05)
                continue
            try:
                async for event in targeted_stream(
                    self.session, self.key, watched, self.exit_feed_metrics
                ):
                    now = time.time()
                    market.consume(
                        event["transaction"],
                        event["slot"],
                        self.fx,
                        now,
                        event.get("transactionIndex"),
                        event.get("_zeta_pool"),
                    )
                    if hasattr(self.broker, "observe_transaction"):
                        try:
                            self.broker.observe_transaction(event)
                        except (ValueError, KeyError, TypeError, IndexError):
                            self.counts["prepared_state_decode_errors"] += 1
                    for mint, value in market.marks.items():
                        self.counts["max_held_feed_chain_age_seconds"] = max(
                            self.counts.get("max_held_feed_chain_age_seconds", 0),
                            now - value[1],
                        )
                        if 0 <= now - value[1] < 2:
                            self.exit_marks[mint] = value
                    self.check_exits()
            except JournalFailure:
                raise
            except Exception as error:
                self.engine._save(
                    "exit_feed_error", {"at": time.time(), **diagnostic(error)}
                )
                market = Market()
                self.exit_marks.clear()
                await asyncio.sleep(0.25)

    async def feed_loop(self):
        while self.running:
            try:
                async for event in activated_stream(
                    self.session, self.key, lambda: self.market.coins, self.feed_metrics
                ):
                    self.process_event(event)
            except JournalFailure:
                raise
            except Exception as e:
                self.engine._save(
                    "feed_error",
                    {
                        "at": time.time(),
                        **diagnostic(e),
                        "metrics": {
                            k: v
                            for k, v in self.feed_metrics.items()
                            if type(v) in (int, float)
                        },
                        "watched_pools": len(self.market.coins),
                    },
                )
                self.feed_gap_pending = True
                self.market.disconnected()
                self.engine.alert("feed_gap_" + type(e).__name__)
                if self.shadow:
                    self.shadow.publish("gap")
                await asyncio.sleep(1)

    async def run(self, entry_seconds=300, new_session=False, parallel_paper=False):
        if not math.isfinite(entry_seconds) or not 0 < entry_seconds <= (
            3600 if parallel_paper else PILOT_MAX_ENTRY_SECONDS
        ):
            raise ValueError("Entry window exceeds configured bound")
        if new_session:
            state = self.engine.state
            if (
                not state.get("entry_window_closed")
                or any(p["state"] in OPEN for p in state["positions"].values())
                or any(not a["resolved"] for a in state["attempts"].values())
            ):
                raise ValueError(
                    "New session requires a closed entry window, no open positions and no unresolved attempts"
                )
        self.fx = await self.broker.fx()
        self.fx_at = time.time()
        await self.recover()
        if new_session:
            previous = self.engine.state.pop("entry_deadline", None)
            self.engine.state["entry_window_closed"] = False
            self.engine._save(
                "new_session_requested", {"previous_entry_deadline": previous}
            )
        # Restart preserves the original deadline instead of granting new time.
        if "entry_deadline" not in self.engine.state:
            self.engine.state["entry_deadline"] = time.time() + entry_seconds
            self.engine._save(
                "entry_window_started",
                {"deadline": self.engine.state["entry_deadline"]},
            )
        if parallel_paper:
            from .shadow import ShadowProcess, atomic
            from .config import HOME

            folder = (
                HOME
                / "execution/runtime/paper_comparison"
                / str(int(self.engine.state["entry_deadline"] * 1000))
            )
            self.shadow = ShadowProcess(
                folder,
                self.engine.state["entry_deadline"],
                self.fx,
                self.key,
                position_usd=self.engine.settings.position_usd,
            )
            if not (folder / "live_baseline.json").exists():
                atomic(
                    folder / "live_baseline.json",
                    {
                        "at": time.time(),
                        "account": self.engine.summary(),
                        "entry_deadline": self.engine.state["entry_deadline"],
                    },
                )
            self.engine.state["paper_comparison_path"] = str(folder)
            self.engine._save("parallel_paper_started", {"path": str(folder)})
        self.engine.entries_enabled = not self.entry_window_expired()

        async def window():
            if not self.entry_window_expired():
                await asyncio.sleep(
                    max(0, self.engine.state["entry_deadline"] - time.time())
                )
            self.close_entry_window()
            await self.drain()

        tasks = [
            asyncio.create_task(f())
            for f in (
                self.price_loop,
                self.timer_loop,
                self.feed_loop,
                self.held_price_loop,
                self.health_loop,
            )
        ]
        if not self.paper and hasattr(self.broker, "prepare_loop"):
            tasks.append(
                asyncio.create_task(
                    self.broker.prepare_loop(
                        lambda: self.market.coins,
                        lambda: self.running,
                        self.prepared_error,
                    )
                )
            )
            tasks.append(
                asyncio.create_task(
                    self.broker.block_loop(lambda: self.running, self.prepared_error)
                )
            )
        controller = asyncio.create_task(window())
        try:
            done, _ = await asyncio.wait(
                [*tasks, controller], return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                task.result()
            if controller not in done:
                raise RuntimeError("Runtime worker ended before drain completed")
        finally:
            try:
                self.close_entry_window()
            finally:
                self.running = False
                workers = [*tasks, controller, *self.tasks.values()]
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                if self.shadow:
                    await self.shadow.finish()
                    from .shadow import atomic

                    atomic(
                        self.shadow.folder / "live_final.json",
                        {
                            "at": time.time(),
                            "account": self.engine.summary(),
                            "paper_failed": self.shadow.failed,
                        },
                    )
