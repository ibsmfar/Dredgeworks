"""Isolated, read-only cap experiment. Never holds a wallet or sends transactions.

Price estimates use fresh RPC pool states plus each scenario's accumulated
hypothetical reserve changes. These are counterfactual estimates, not fills.
"""

import asyncio, copy, hashlib, json, multiprocessing, queue, time, math
from collections import Counter
from pathlib import Path
from .direct_pumpswap import (
    decode,
    quote,
    mint_supply,
    token,
    GLOBAL,
    FEES,
    FEE_PROGRAM,
    PROGRAM,
    TOKEN,
    WSOL,
)

CAPS = (5, 10, 20, 30, 50, 80, 100)
FEE = 10000
SETUP = 1513840
VOLUME_SETUP = 1346200


def atomic(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, allow_nan=False))
    temp.replace(path)


def calibration():
    # Latest completed session: include builds cancelled after construction, not
    # just the fast survivors. Sparse confirmation samples remain a limitation.
    import sqlite3

    path = Path(__file__).parent / "runtime/live/ledger.sqlite"
    c = sqlite3.connect("file:" + str(path.resolve()) + "?mode=ro", uri=True)
    end = c.execute(
        "select max(id) from events where kind='drain_complete'"
    ).fetchone()[0]
    start = c.execute(
        "select max(id) from events where kind='entry_window_started' and id<?", (end,)
    ).fetchone()[0]
    rows = [
        (k, json.loads(d))
        for k, d in c.execute(
            "select kind,data from events where id between ? and ?", (start, end)
        )
    ]
    c.close()
    result = {"source": {"first_event": start, "last_event": end}, "build_by_side": {}}
    for side in ("buy", "sell"):
        values = [
            d["measurements"]["submitted_to_observed_seconds"]
            for k, d in rows
            if k == "fill"
            and d["side"] == side
            and d.get("measurements", {}).get("submitted_to_observed_seconds")
            is not None
        ]
        builds = [
            d["seconds"]
            for k, d in rows
            if k == "build_completed" and d["side"] == side
        ]
        if not values or not builds:
            raise ValueError("Missing execution calibration")
        result[side] = values
        result["build_by_side"][side] = builds
    return result


class Book:
    def __init__(self, cap, fx, deadline, delays, state=None, position_usd=0.5):
        if position_usd not in (0.5, 1.0):
            raise ValueError("Unsupported paper ticket size")
        if state and state.get("position_usd", 0.5) != position_usd:
            raise ValueError("Paper restart ticket mismatch")
        self.cap = cap
        self.delays = delays
        self.events = []
        self.position_usd = position_usd
        self.s = state or {
            "position_usd": position_usd,
            "cap_usd": cap,
            "deadline": deadline,
            "fx_initial": fx,
            "initial_cash": int(100 / fx * 1e9),
            "cash": int(100 / fx * 1e9),
            "fee_cash": int(50 / fx * 1e9),
            "initial_fee_cash": int(50 / fx * 1e9),
            "fee_reserved": 0,
            "fees": 0,
            "deposits": 0,
            "lots": {},
            "seen": {},
            "skips": {},
            "impact": {},
            "mint_accounts": [],
            "volume_account": False,
            "sequence": 0,
            "gross": 0,
            "cashflow_usd": 0,
            "fee_usd": 0,
            "entries_paused": False,
            "halted": False,
            "coverage_gaps": 0,
            "complete": False,
            "valid": True,
            "peak_equity": int(150 / fx * 1e9),
            "max_drawdown": 0,
            "equity": None,
            "marks_missing": 0,
        }

    def log(self, kind, **data):
        self.events.append({"at": time.time(), "kind": kind, **data})

    def skip(self, reason):
        self.s["skips"][reason] = self.s["skips"].get(reason, 0) + 1

    def active(self):
        return [
            p
            for p in self.s["lots"].values()
            if p["state"] not in ("closed", "cancelled")
        ]

    def signal(self, d, now):
        s = self.s
        if (
            s.get("entries_paused", False)
            or s.get("halted", False)
            or now >= s["deadline"]
        ):
            return
        if not math.isfinite(d["fx"]) or d["fx"] <= 0:
            return
        sig = d["signal"]
        if sig in s["seen"]:
            return
        s["seen"][sig] = now
        if now - d["at"] > 1:
            self.skip("stale_signal")
            return
        live = self.active()
        if any(
            p["mint"] == d["mint"]
            and p["state"] in ("exit", "sell_build", "sell_pending")
            for p in live
        ):
            self.skip("exit_priority")
            return
        if len(live) >= int(self.cap / self.position_usd):
            self.skip("capacity")
            return
        cost = int(self.position_usd / d["fx"] * 1e9)
        if cost > s["cash"]:
            self.skip("cash")
            return
        if s["fee_cash"] < 2 * FEE:
            self.skip("fee_budget")
            return
        s["cash"] -= cost
        s["fee_cash"] -= 2 * FEE
        s["fee_reserved"] += 2 * FEE
        s["sequence"] += 1
        p = {
            "id": s["sequence"],
            "signal": sig,
            "mint": d["mint"],
            "pool": d["pool"],
            "signal_at": d["at"],
            "cost": cost,
            "state": "buy",
            "tokens": 0,
            "fee_reserve": 2 * FEE,
            "setup_reserve": 0,
            "entry_fx": d["fx"],
        }
        s["lots"][str(p["id"])] = p
        self.log("reserved", lot=copy.deepcopy(p))

    def cancel(self, p, reason):
        self.s["cash"] += p["cost"]
        self.release(p)
        p["state"] = "cancelled"
        self.skip(reason)
        self.log("cancelled", id=p["id"], reason=reason)

    def release(self, p):
        self.s["fee_cash"] += p["fee_reserve"]
        self.s["fee_reserved"] -= p["fee_reserve"]
        p["fee_reserve"] = 0

    def charge(self, p, fee=FEE, setup=0):
        total = fee + setup
        assert p["fee_reserve"] >= total
        p["fee_reserve"] -= total
        self.s["fee_reserved"] -= total
        self.s["fees"] += fee
        self.s["deposits"] += setup
        self.s["fee_usd"] += fee / 1e9 * self.s.get("current_fx", self.s["fx_initial"])

    def estimate(self, p, side, snapshot):
        pool, g, fees, base, physical, supply = copy.deepcopy(snapshot["pricing"])
        db, dq = self.s["impact"].get(p["pool"], [0, 0])
        # Retain approximate own market impact across refreshes. Historical market
        # reactions and exact redistribution of protocol fees cannot be replayed.
        return quote(
            pool,
            g,
            fees,
            base + db,
            physical + dq,
            supply,
            p["cost"] if side == "buy" else p["tokens"],
            side,
        )

    def impact(self, p, side, output):
        db, dq = self.s["impact"].get(p["pool"], [0, 0])
        self.s["impact"][p["pool"]] = (
            [db - output, dq + p["cost"]]
            if side == "buy"
            else [db + p["tokens"], dq - output]
        )

    def latency(self, p, side):
        n = int.from_bytes(
            hashlib.sha256((p["signal"] + side).encode()).digest()[:8], "little"
        )
        values = self.delays[side]
        return values[n % len(values)]

    def build_latency(self, p, side):
        if "build_by_side" not in self.delays:
            return self.delays["build_seconds"]
        values = self.delays["build_by_side"][side]
        n = int.from_bytes(
            hashlib.sha256((p["signal"] + side + "build").encode()).digest()[:8],
            "little",
        )
        return values[n % len(values)]

    def step(self, now, marks, snapshots, fx):
        s = self.s
        s["current_fx"] = fx
        live = self.active()
        for p in live:
            if p["state"] == "buy" and (
                s.get("entries_paused", False)
                or s.get("halted", False)
                or now >= s["deadline"]
                or now - p["signal_at"] > 1
            ):
                self.cancel(p, "stale_or_window")
                continue
            if p["state"] == "open":
                mark = marks.get(p["mint"])
                reason = None
                if now >= p["entry_at"] + 300:
                    reason = "timeout"
                elif mark and now - mark[1] < 2:
                    change = mark[0] / (p["cost"] / p["tokens"]) - 1
                    if change >= 0.2:
                        reason = "take_profit"
                    elif change <= -0.1:
                        reason = "stop_loss"
                if reason:
                    p.update(state="exit", trigger_at=now, reason=reason)
        # Complete pending submissions only against a fresh real snapshot.
        for p in self.active():
            if p["state"] not in ("buy_pending", "sell_pending") or now < p["due"]:
                continue
            snap = snapshots.get(p["pool"])
            if not snap or now - snap["at"] > 2:
                continue
            side = "buy" if p["state"] == "buy_pending" else "sell"
            try:
                out = self.estimate(p, side, snap)
            except ValueError:
                # No fabricated fill from stale/invalid liquidity. Keep required exits.
                if side == "buy":
                    self.charge(p)
                    self.cancel(p, "liquidity_rejection")
                else:
                    self.skip("exit_liquidity_unavailable")
                    p["due"] = now + 2
                continue
            if side == "buy" and out < p["minimum"]:
                self.charge(p)
                self.cancel(p, "onchain_entry_slippage")
                continue
            if side == "buy":
                setup = (0 if p["mint"] in s["mint_accounts"] else SETUP) + (
                    0 if s["volume_account"] else VOLUME_SETUP
                )
                self.charge(p, setup=setup)
                self.impact(p, side, out)
                p.update(state="open", tokens=out, entry_at=now, entry_fx=fx)
                s["cashflow_usd"] -= p["cost"] / 1e9 * fx
                if p["mint"] not in s["mint_accounts"]:
                    s["mint_accounts"].append(p["mint"])
                s["volume_account"] = True
            else:
                self.charge(p)
                self.impact(p, side, out)
                s["cash"] += out
                s["gross"] += out - p["cost"]
                self.release(p)
                p.update(
                    state="closed",
                    exit_at=now,
                    proceeds=out,
                    pnl=out - p["cost"],
                    exit_fx=fx,
                )
                s["cashflow_usd"] += out / 1e9 * fx
            self.log("fill", side=side, lot=copy.deepcopy(p), output=out)
        # Match runtime: entry builds bounded; each held lot starts its exit independently.
        live = self.active()
        locked = {p["mint"] for p in live if p["state"] == "buy_build"}
        pending_buys = {p["mint"] for p in live if p["state"] == "buy_pending"}
        building = sum(p["state"] == "buy_build" for p in live)
        for p in sorted(live, key=lambda p: (p["state"] != "exit", p["id"])):
            if p["state"] not in ("buy", "exit"):
                continue
            if p["state"] == "buy" and (p["mint"] in locked or building >= 2):
                continue
            if p["state"] == "buy" and p["mint"] in pending_buys:
                continue
            if p["state"] == "buy" and any(
                x["mint"] == p["mint"] and x["state"] == "exit" for x in live
            ):
                self.cancel(p, "same_mint_exit_priority")
                continue
            snap = snapshots.get(p["pool"])
            if not snap or now - snap["at"] > 2:
                continue
            side = "buy" if p["state"] == "buy" else "sell"
            if side == "buy" and snap.get("unsupported"):
                self.cancel(p, "unsupported_pool")
                continue
            try:
                out = self.estimate(p, side, snap)
            except ValueError:
                if side == "buy":
                    self.cancel(p, "quote_rejection")
                continue
            setup = (
                (0 if p["mint"] in s["mint_accounts"] else SETUP)
                + (0 if s["volume_account"] else VOLUME_SETUP)
                if side == "buy"
                else 0
            )
            extra = max(
                0, (2 * FEE + setup if side == "buy" else FEE) - p["fee_reserve"]
            )
            if extra > s["fee_cash"]:
                if side == "buy":
                    self.cancel(p, "setup_budget")
                else:
                    self.skip("exit_fee_budget")
                continue
            s["fee_cash"] -= extra
            s["fee_reserved"] += extra
            p["fee_reserve"] += extra
            p.update(
                state=side + "_build",
                due=now + self.build_latency(p, side),
                minimum=out * 99 // 100 if side == "buy" else 0,
                setup_reserve=setup,
            )
            if side == "buy":
                building += 1
                locked.add(p["mint"])
        for p in self.active():
            if p["state"] not in ("buy_build", "sell_build") or now < p["due"]:
                continue
            side = "buy" if p["state"] == "buy_build" else "sell"
            if side == "buy" and (
                s.get("entries_paused", False)
                or s.get("halted", False)
                or now >= s["deadline"]
                or now - p["signal_at"] > 1
            ):
                self.cancel(p, "stale_after_build")
                continue
            p.update(
                state=side + "_pending",
                submitted_at=now,
                due=now + self.latency(p, side),
            )
        if now >= s["deadline"] and not self.active():
            s["complete"] = True

    def summary(self, now, snapshots):
        s = self.s
        value = s["cash"] + s["fee_cash"] + s["fee_reserved"] + s["deposits"]
        missing = 0
        groups = {}
        for p in self.active():
            if p["tokens"]:
                group = groups.setdefault(p["pool"], dict(p, tokens=0))
                group["tokens"] += p["tokens"]
            else:
                value += p["cost"]
        for pool, p in groups.items():
            snap = snapshots.get(pool)
            try:
                if not snap or now - snap["at"] > 2:
                    raise ValueError()
                value += self.estimate(p, "sell", snap)
            except ValueError:
                missing += 1
        if not missing:
            s["peak_equity"] = max(s["peak_equity"], value)
            s["max_drawdown"] = max(s["max_drawdown"], s["peak_equity"] - value)
            s["equity"] = value
        else:
            s["equity"] = None
        s["marks_missing"] = missing
        closed = [p for p in s["lots"].values() if p["state"] == "closed"]
        winners = [p for p in closed if p["pnl"] > 0]
        losers = [p for p in closed if p["pnl"] <= 0]
        mean = lambda values: sum(values) / len(values) if values else None
        return {
            "wins": len(winners),
            "losses": len(losers),
            "mean_hold_seconds": mean([p["exit_at"] - p["entry_at"] for p in closed]),
            "mean_win_return": mean([p["pnl"] / p["cost"] for p in winners]),
            "mean_loss_return": mean([p["pnl"] / p["cost"] for p in losers]),
            "mean_entry_seconds": mean(
                [
                    p["entry_at"] - p["signal_at"]
                    for p in s["lots"].values()
                    if p.get("entry_at") is not None
                ]
            ),
            "mean_exit_seconds": mean([p["exit_at"] - p["trigger_at"] for p in closed]),
            "cap": self.cap,
            "open": len(self.active()),
            "closed": sum(p["state"] == "closed" for p in s["lots"].values()),
            "net_cashflow_usd": s["cashflow_usd"] - s["fee_usd"],
            "positive_signals": len(s["seen"]),
            "attempted_entries": s["sequence"],
            "net_realized_sol": (s["gross"] - s["fees"]) / 1e9,
            "net_realized_usd_at_initial_fx": (s["gross"] - s["fees"])
            / 1e9
            * s["fx_initial"],
            "fees_sol": s["fees"] / 1e9,
            "deposits_sol": s["deposits"] / 1e9,
            "equity_sol": None if s["equity"] is None else s["equity"] / 1e9,
            "sampled_mtm_drawdown_sol": s["max_drawdown"] / 1e9,
            "missing_marks": missing,
            "skips": s["skips"],
            "valid": s["valid"],
            "coverage_gaps": s.get("coverage_gaps", 0),
            "entries_paused": s.get("entries_paused", False),
            "halted": s.get("halted", False),
            "complete": s["complete"],
        }


class ShadowProcess:
    def __init__(self, folder, deadline, fx, key, position_usd=0.5):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.failed = False
        ctx = multiprocessing.get_context("spawn")
        self.queue = ctx.Queue(maxsize=4096)
        self.process = ctx.Process(
            target=child,
            args=(
                str(folder),
                deadline,
                fx,
                key,
                calibration(),
                self.queue,
                position_usd,
            ),
            daemon=True,
        )
        self.process.start()

    def publish(self, kind, **data):
        if self.failed or (self.folder / "COMPLETE.json").exists():
            return
        try:
            if not self.process.is_alive():
                raise RuntimeError("Shadow process exited")
            self.queue.put_nowait({"kind": kind, **data})
        except (queue.Full, RuntimeError):
            self.failed = True
            atomic(
                self.folder / "INVALID.json",
                {"reason": "shadow_queue_overflow_or_process_exit", "at": time.time()},
            )

    def complete(self):
        if (self.folder / "COMPLETE.json").exists():
            return True
        if not self.process.is_alive():
            self.failed = True
            if not (self.folder / "INVALID.json").exists():
                atomic(
                    self.folder / "INVALID.json",
                    {"reason": "process_exited_without_completion", "at": time.time()},
                )
        return self.failed or (self.folder / "INVALID.json").exists()

    async def finish(self):
        if not self.complete():
            self.publish("stop")
        await asyncio.to_thread(self.process.join, 3)
        if self.process.is_alive():
            self.process.terminate()
            await asyncio.to_thread(self.process.join, 2)
        self.queue.close()
        self.queue.cancel_join_thread()


def child(folder, deadline, fx, key, delays, inbox, position_usd=0.5):
    try:
        asyncio.run(work(Path(folder), deadline, fx, key, delays, inbox, position_usd))
    except Exception as e:
        atomic(
            Path(folder) / "INVALID.json",
            {"reason": type(e).__name__, "at": time.time()},
        )


async def work(folder, deadline, fx, key, delays, inbox, position_usd=0.5):
    import aiohttp, ssl, certifi
    from .transport import RPC

    manifest = {
        "caps": CAPS,
        "deadline": deadline,
        "position_usd": position_usd,
        "virtual_trading_bankroll_usd": 100,
        "virtual_fee_bankroll_usd": 50,
        "scheduler": "independent_exits_entry_build_limit_2",
        "network_fee_lamports": FEE,
        "new_mint_deposit_lamports": SETUP,
        "first_volume_deposit_lamports": VOLUME_SETUP,
        "latency": delays,
        "entry_slippage_bps": 100,
        "exit_minimum": 0,
        "max_rpc_batches_per_second": 4,
        "pools_per_refresh_batch": 15,
        "initial_fx": fx,
        "barriers": {"take_profit": 0.2, "stop_loss": -0.1, "timeout_seconds": 300},
        "limitations": [
            "Not executable fills; no guarantee of provider/validator inclusion",
            "Build delays sampled from latest completed session including cancelled builds; successful confirmation sample can be sparse and excludes unresolved/failure tails",
            "No synthetic validator outage or transaction-expiry probability; observed RPC failures delay pricing",
            "Counterfactual pool impact uses approximate reserve changes; other traders responses are unknown",
            "Observed baseline includes the real pilot trades",
            "Zero-minimum exits do not replay historical slippage failures",
            "Setup deposits estimated; no refund assumed",
            "MTM sampled every second only when all quotes fresh",
            "API errors and missing/stale liquidity delay fills; no stale-price liquidation",
        ],
    }
    if not (folder / "manifest.json").exists():
        atomic(folder / "manifest.json", manifest)
    from .replay_tape import ReplayTape

    tape = ReplayTape(folder)
    tape.record("configuration", time.time(), manifest)
    books = [
        Book(
            cap,
            fx,
            deadline,
            delays,
            json.loads((folder / f"cap_{cap}.json").read_text())
            if (folder / f"cap_{cap}.json").exists()
            else None,
            position_usd=position_usd,
        )
        for cap in CAPS
    ]
    if (folder / "comparison.json").exists():
        for b in books:
            b.s.update(valid=False, halted=True)
    marks = {}
    snapshots = {}
    wanted = {}
    attempted = {}
    last_save = 0
    last_rpc = 0
    stop = False
    errors = Counter()
    fetch = None
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=5),
        connector=aiohttp.TCPConnector(
            ssl=ssl.create_default_context(cafile=certifi.where())
        ),
    ) as session:
        rpc = RPC(session, key)

        async def refresh(pools):
            initial = (
                await rpc.call(
                    "getMultipleAccounts",
                    [pools, {"encoding": "base64", "commitment": "processed"}],
                )
            )["value"]
            decoded = {}
            for pool, account in zip(pools, initial):
                try:
                    decoded[pool] = decode(account, "Pool", PROGRAM)
                except ValueError:
                    errors["unsupported_pool"] += 1
            names = list(
                dict.fromkeys(
                    [GLOBAL, FEES]
                    + [
                        v
                        for pool, p in decoded.items()
                        for v in (
                            pool,
                            p["base_mint"],
                            p["pool_base_token_account"],
                            p["pool_quote_token_account"],
                        )
                    ]
                )
            )
            at = time.time()
            ac = (
                await rpc.call(
                    "getMultipleAccounts",
                    [names, {"encoding": "base64", "commitment": "processed"}],
                )
            )["value"]
            accounts = dict(zip(names, ac))
            result = {}
            for pool, old in decoded.items():
                try:
                    p = decode(accounts[pool], "Pool", PROGRAM)
                    if any(
                        p[k] != old[k]
                        for k in (
                            "base_mint",
                            "pool_base_token_account",
                            "pool_quote_token_account",
                        )
                    ):
                        raise ValueError("Pool changed")
                    base = accounts[p["base_mint"]]
                    pricing = [
                        p,
                        decode(accounts[GLOBAL], "GlobalConfig", PROGRAM),
                        decode(accounts[FEES], "FeeConfig", FEE_PROGRAM),
                        token(
                            accounts[p["pool_base_token_account"]],
                            p["base_mint"],
                            pool,
                            base["owner"],
                        ),
                        token(
                            accounts[p["pool_quote_token_account"]], WSOL, pool, TOKEN
                        ),
                        mint_supply(base),
                    ]
                    result[pool] = {
                        "at": at,
                        "pricing": pricing,
                        "unsupported": p["is_cashback_coin"] or p["quote_mint"] != WSOL,
                    }
                except (ValueError, KeyError, TypeError):
                    errors["pool_decode"] += 1
            return result

        while True:
            now = time.time()
            for _ in range(500):
                try:
                    d = inbox.get_nowait()
                except queue.Empty:
                    break
                if d["kind"] in ("stop", "gap", "resume", "marks", "signal"):
                    tape.record(
                        "input",
                        now,
                        {
                            k: v
                            for k, v in d.items()
                            if k
                            in ("kind", "marks", "fx", "signal", "mint", "pool", "at")
                        },
                    )
                if d["kind"] == "stop":
                    stop = True
                    break
                if d["kind"] == "gap":
                    marks.clear()
                    snapshots.clear()
                    for b in books:
                        b.s.update(
                            valid=False,
                            entries_paused=True,
                            coverage_gaps=b.s.get("coverage_gaps", 0) + 1,
                        )
                        b.log("coverage_gap")
                if d["kind"] == "resume":
                    for b in books:
                        b.s["entries_paused"] = False
                        b.log("eligible_feed_resumed")
                if d["kind"] == "marks":
                    marks.update(d["marks"])
                    fx = d["fx"]
                if d["kind"] == "signal":
                    wanted[d["pool"]] = now
                    for b in books:
                        b.signal(d, now)
            if (folder / "INVALID.json").exists():
                for b in books:
                    b.s.update(valid=False, halted=True)
            if fetch and fetch[1].done():
                pools, task = fetch
                try:
                    update = task.result()
                    snapshots.update(update)
                    tape.record("snapshots", now, update)
                except Exception as e:
                    errors[type(e).__name__] += 1
                fetch = None
            tape.record(
                "tick", now, {"fx": fx, "halted": (folder / "INVALID.json").exists()}
            )
            for b in books:
                b.step(now, marks, snapshots, fx)
            active = {p["pool"] for b in books for p in b.active()}
            wanted = {
                pool: t for pool, t in wanted.items() if now - t < 2 or pool in active
            }
            for pool in active:
                wanted.setdefault(pool, now)
            if not fetch and wanted and now - last_rpc >= 0.5:
                pools = sorted(wanted, key=lambda p: attempted.get(p, 0))[:15]
                for pool in pools:
                    attempted[pool] = now
                fetch = (pools, asyncio.create_task(refresh(pools)))
                last_rpc = now
            if now - last_save >= 1 or stop or all(b.s["complete"] for b in books):
                summaries = []
                for b in books:
                    summaries.append(b.summary(now, snapshots))
                    atomic(folder / f"cap_{b.cap}.json", b.s)
                    if b.events:
                        with (folder / f"cap_{b.cap}_events.jsonl").open("a") as out:
                            for event in b.events:
                                out.write(json.dumps(event) + "\n")
                        b.events.clear()
                atomic(
                    folder / "comparison.json",
                    {
                        "at": now,
                        "simulated": True,
                        "fx": fx,
                        "rpc_errors": dict(errors),
                        "priced_pools": len(snapshots),
                        "replay_incomplete": tape.stopped,
                        "caps": summaries,
                        "delta_vs_5_sol": {
                            str(x["cap"]): x["net_realized_sol"]
                            - summaries[0]["net_realized_sol"]
                            for x in summaries
                        },
                    },
                )
                last_save = now
            if all(b.s["complete"] for b in books):
                atomic(folder / "COMPLETE.json", {"at": now})
                break
            if stop:
                atomic(folder / "INTERRUPTED.json", {"at": now})
                break
            await asyncio.sleep(0.05)
        if fetch:
            fetch[1].cancel()
            await asyncio.gather(fetch[1], return_exceptions=True)
