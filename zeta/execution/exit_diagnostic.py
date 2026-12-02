"""Paper-only matched-entry exit experiment. No wallet access or transaction sends."""

import argparse, asyncio, copy, json, math, statistics, time, ssl
from collections import Counter
from pathlib import Path
import aiohttp, certifi
from .config import HOME, api_key
from .market import Market, WSOL
from .model import Model
from .runtime import Runtime
from .transport import RPC
from .shadow import calibration, atomic, FEE
from .direct_pumpswap import (
    decode,
    quote,
    token,
    mint_supply,
    PROGRAM,
    GLOBAL,
    FEES,
    FEE_PROGRAM,
)
from .replay_tape import ReplayTape

POLICIES = {
    "baseline": (-0.10, 0.20, 300),
    "early_stop": (-0.05, 0.20, 300),
    "longer_winner": (-0.10, 0.30, 600),
    "trailing_winner": (-0.10, None, 600),
}


class ReadRPC(RPC):
    async def call(self, method, params):
        if method not in (
            "getMultipleAccounts",
            "getSignaturesForAddress",
            "getTransaction",
            "getSlot",
        ):
            raise ValueError("Diagnostic RPC method forbidden")
        return await super().call(method, params)


class Experiment:
    def __init__(self, delays):
        self.delays = delays
        self.lots = []
        self.seen = set()
        self.counts = Counter()
        self.gaps = 0

    def propose(self, signal, mint, pool, fx, at, price):
        if signal in self.seen:
            return
        self.seen.add(signal)
        if sum(at < p["end"] and p["state"] != "cancelled" for p in self.lots) >= 23:
            self.counts["matched_capacity_skips"] += 1
            return
        self.lots.append(
            dict(
                signal=signal,
                mint=mint,
                pool=pool,
                fx=fx,
                at=at,
                cost=int(1e9 / fx),
                state="quote",
                end=at + 605,
                signal_price=price,
                policies={},
            )
        )

    def step(self, now, marks, snaps):
        for p in self.lots:
            if p["state"] == "cancelled" or now > p["end"]:
                continue
            snap = snaps.get(p["pool"])
            fresh = snap and 0 <= now - snap["requested_at"] <= 2
            if p["state"] in ("quote", "entry"):
                if now - p["at"] > 5:
                    p["state"] = "cancelled"
                    self.counts["entry_data_timeout"] += 1
                    continue
                if not fresh:
                    continue
                try:
                    out = quote(*snap["pricing"], p["cost"], "buy")
                except ValueError:
                    p["state"] = "cancelled"
                    self.counts["unpriceable_entry"] += 1
                    continue
                if p["state"] == "quote":
                    p.update(
                        state="entry",
                        minimum=out * 99 // 100,
                        due=now + self.delays["entry"],
                    )
                    continue
                if now < p["due"] or snap["requested_at"] < p["due"]:
                    continue
                if out < p["minimum"]:
                    p["state"] = "cancelled"
                    p["failed_fee"] = FEE
                    self.counts["entry_slippage_failures"] += 1
                    continue
                p.update(
                    state="open",
                    tokens=out,
                    entry_at=now,
                    end=now + 660,
                    entry_price=p["cost"] / out,
                )
                p["policies"] = {name: {"peak": 0.0} for name in POLICIES}
            if p["state"] != "open":
                continue
            mark = marks.get(p["mint"])
            ret = (
                mark[0] / p["entry_price"] - 1
                if mark and 0 <= now - mark[1] <= 2
                else None
            )
            proceeds = None
            if fresh:
                try:
                    proceeds = quote(*snap["pricing"], p["tokens"], "sell")
                except ValueError:
                    self.counts["unpriceable_exit"] += 1
            for name, (stop, target, timeout) in POLICIES.items():
                v = p["policies"][name]
                if proceeds is not None:
                    qr = proceeds / p["cost"] - 1
                    if "exit_at" in v:
                        v["post_exit_best_return"] = max(
                            v.get("post_exit_best_return", v["return"]), qr
                        )
                        continue
                if "trigger_at" not in v:
                    if ret is not None:
                        v["peak"] = max(v["peak"], ret)
                    reason = None
                    if now >= p["entry_at"] + timeout:
                        reason = "timeout"
                    elif ret is not None:
                        if ret <= stop:
                            reason = "stop"
                        elif target is not None and ret >= target:
                            reason = "target"
                        elif (
                            name == "trailing_winner"
                            and v["peak"] >= 0.2
                            and (1 + ret) <= (1 + v["peak"]) * 0.9
                        ):
                            reason = "trailing"
                    if reason:
                        v.update(
                            trigger_at=now,
                            reason=reason,
                            trigger_return=ret,
                            previous_return=p.get("previous_return"),
                            gap_count=self.gaps,
                        )
                if (
                    "trigger_at" in v
                    and proceeds is not None
                    and snap["requested_at"] >= v["trigger_at"]
                ):
                    if "first_quote" not in v:
                        v.update(
                            first_quote=proceeds,
                            first_quote_at=snap["observed_at"],
                            first_quote_return=proceeds / p["cost"] - 1,
                        )
                    if snap["requested_at"] >= v["trigger_at"] + self.delays["exit"]:
                        v.update(
                            exit_at=now,
                            proceeds=proceeds,
                            return_value=proceeds / p["cost"] - 1,
                        )
                        v["return"] = v.pop("return_value")
                        v["net_sol"] = (proceeds - p["cost"] - 2 * FEE) / 1e9
            if ret is not None:
                p["previous_return"] = ret

    def summary(self):
        def percentile(values, p):
            if not values:
                return None
            v = sorted(values)
            x = (len(v) - 1) * p
            i = int(x)
            return v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * (x - i)

        policies = {}
        for name in POLICIES:
            pairs = [
                (p, p["policies"][name])
                for p in self.lots
                if name in p["policies"] and "exit_at" in p["policies"][name]
            ]
            losses = [v["return"] for p, v in pairs if v["return"] < 0]
            wins = [v["return"] for p, v in pairs if v["return"] > 0]
            coins = {}
            for p, v in pairs:
                coins.setdefault(p["mint"], []).append(v["net_sol"] * p["fx"])
            policies[name] = {
                "closed": len(pairs),
                "coins": len(coins),
                "net_usd_at_entry_fx": sum(v["net_sol"] * p["fx"] for p, v in pairs)
                - sum(p.get("failed_fee", 0) / 1e9 * p["fx"] for p in self.lots),
                "mean_winner": statistics.mean(wins) if wins else None,
                "mean_loser": statistics.mean(losses) if losses else None,
                "worst_loss": min(losses) if losses else None,
                "loss_return_p05": percentile(losses, 0.05),
                "loss_return_median": percentile(losses, 0.5),
                "winning_trades": len(wins),
                "losing_trades": len(losses),
                "round_trip_network_fees_sol": len(pairs) * 2 * FEE / 1e9,
                "mean_first_quote_return_on_stop": statistics.mean(q)
                if (
                    q := [
                        v["first_quote_return"]
                        for p, v in pairs
                        if v["reason"] == "stop"
                    ]
                )
                else None,
                "equal_coin_mean_net_per_trade_usd": statistics.mean(
                    [statistics.mean(v) for v in coins.values()]
                )
                if coins
                else None,
                "per_coin_net_usd": {k: sum(v) for k, v in coins.items()},
                "unresolved": sum(
                    name in p["policies"] and "exit_at" not in p["policies"][name]
                    for p in self.lots
                ),
            }
        return {
            "counts": dict(self.counts),
            "matched_entries": sum(p["state"] == "open" for p in self.lots),
            "signal_coins": len({p["mint"] for p in self.lots}),
            "coverage_gaps": self.gaps,
            "policies": policies,
            "failed_entry_fees_sol": sum(p.get("failed_fee", 0) for p in self.lots)
            / 1e9,
        }


async def refresh(rpc, pools):
    first = (
        await rpc.call(
            "getMultipleAccounts",
            [pools, {"encoding": "base64", "commitment": "processed"}],
        )
    )["value"]
    decoded = {}
    for p, a in zip(pools, first):
        try:
            decoded[p] = decode(a, "Pool", PROGRAM)
        except (ValueError, KeyError, TypeError):
            continue
    if not decoded:
        return {}
    names = list(
        dict.fromkeys(
            [GLOBAL, FEES]
            + [
                a
                for pool, p in decoded.items()
                for a in (
                    pool,
                    p["base_mint"],
                    p["pool_base_token_account"],
                    p["pool_quote_token_account"],
                )
            ]
        )
    )
    requested = time.time()
    batch = await rpc.call(
        "getMultipleAccounts",
        [names, {"encoding": "base64", "commitment": "processed"}],
    )
    observed = time.time()
    accounts = dict(zip(names, batch["value"]))
    out = {}
    for pool, old in decoded.items():
        p = decode(accounts[pool], "Pool", PROGRAM)
        if (
            p["base_mint"] != old["base_mint"]
            or p["quote_mint"] != WSOL
            or p["is_cashback_coin"]
        ):
            continue
        base = accounts[p["base_mint"]]
        out[pool] = {
            "requested_at": requested,
            "observed_at": observed,
            "slot": batch["context"]["slot"],
            "pricing": [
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
                    accounts[p["pool_quote_token_account"]],
                    WSOL,
                    pool,
                    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                ),
                mint_supply(base),
            ],
        }
    return out


async def run(folder, seconds):
    folder.mkdir(parents=True, exist_ok=False)
    raw = calibration()
    delays = {
        side: statistics.mean(
            raw["build_by_side"]["buy" if side == "entry" else "sell"]
        )
        + statistics.mean(raw["buy" if side == "entry" else "sell"])
        for side in ("entry", "exit")
    }
    start = time.time()
    deadline = start + seconds
    experiment = Experiment(delays)
    tape = ReplayTape(folder)
    snaps = {}
    metrics = Counter()
    attempted = {}
    fetch = None
    atomic(
        folder / "manifest.json",
        {
            "started": start,
            "entry_deadline": deadline,
            "hard_deadline": deadline + 665,
            "policies": POLICIES,
            "position_usd": 1,
            "matched_cap_usd": 23,
            "follow_seconds": 600,
            "delays": delays,
            "calibration": raw,
            "frozen_model": json.loads(
                (HOME / "research/FROZEN_CURRENT.json").read_text()
            ),
            "limitations": [
                "Paper quote estimates, not executable fills or transaction simulations",
                "No cumulative synthetic pool impact; each lot is an independent marginal quote on observed pool",
                "Matched entry quote cohort is not a replay of live buy queue/admission; isolates exit rules, not capacity or achievable trade frequency",
                "Common entry cohort retained through 600s follow-up; not a policy-specific capacity backtest",
                "Measured confirmation observation delay includes receipt query time; sparse calibration",
                "AMM fees in quotes; two 10000-lamport network fees per round trip; deposits excluded from PnL",
                "First quote means first fresh sampled pool quote after trigger; polling can miss earlier opportunities",
                "Processed observations may be reorganized; gaps and stale data invalidate uninterrupted coverage",
            ],
        },
    )

    class Sink:
        state = {"positions": {}}

        def reserve_buy(self, signal, mint, fx, price, now):
            if now >= deadline:
                return
            coin = next(
                (c for c in runtime.market.coins.values() if c["mint"] == mint), None
            )
            if coin:
                experiment.propose(signal, mint, coin["pool"], fx, now, price)
                tape.record(
                    "signal",
                    now,
                    {
                        "signal": signal,
                        "mint": mint,
                        "pool": coin["pool"],
                        "fx": fx,
                        "price": price,
                    },
                )

        def _save(self, kind, data):
            tape.record(kind, time.time(), data)
            if kind == "feed_error":
                experiment.gaps += 1

        def alert(self, reason):
            metrics[reason] += 1

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=8),
        connector=aiohttp.TCPConnector(
            ssl=ssl.create_default_context(cafile=certifi.where())
        ),
    ) as session:
        key = api_key()
        rpc = ReadRPC(session, key)
        runtime = Runtime(Sink(), Model(), None, session, key, paper=True)
        runtime.check_exits = lambda: None

        async def prices():
            while True:
                try:
                    async with session.get(
                        "https://api.coinbase.com/v2/prices/SOL-USD/spot"
                    ) as response:
                        price = float((await response.json())["data"]["amount"])
                        if not math.isfinite(price) or price <= 0:
                            raise ValueError()
                        runtime.fx = price
                        runtime.fx_at = time.time()
                except Exception:
                    metrics["fx_errors"] += 1
                await asyncio.sleep(15)

        jobs = [asyncio.create_task(prices())]
        last_save = 0
        last_fetch = 0
        try:
            while runtime.fx is None:
                if time.time() - start > 30:
                    raise RuntimeError("Initial price unavailable")
                await asyncio.sleep(0.1)
            jobs.append(asyncio.create_task(runtime.feed_loop()))
            while time.time() < deadline + 665:
                now = time.time()
                for job in jobs:
                    if job.done():
                        job.result()
                        raise RuntimeError("Diagnostic task stopped")
                if fetch and fetch.done():
                    try:
                        update = fetch.result()
                        snaps.update(update)
                        tape.record("snapshots", now, update)
                    except Exception:
                        metrics["quote_errors"] += 1
                    fetch = None
                tape.record(
                    "tick", now, {"marks": runtime.market.marks, "fx": runtime.fx}
                )
                experiment.step(now, runtime.market.marks, snaps)
                pools = {
                    p["pool"]
                    for p in experiment.lots
                    if p["state"] != "cancelled" and now <= p["end"]
                }
                if pools and not fetch and now - last_fetch >= 0.5:
                    chosen = sorted(pools, key=lambda p: attempted.get(p, 0))[:15]
                    for pool in chosen:
                        attempted[pool] = now
                    fetch = asyncio.create_task(refresh(rpc, chosen))
                    last_fetch = now
                if now - last_save >= 1:
                    status = {
                        "at": now,
                        "phase": "entries" if now < deadline else "follow_up",
                        "entry_deadline": deadline,
                        "transactions_sent": 0,
                        "runtime": dict(runtime.counts),
                        "feed": {
                            k: v
                            for k, v in runtime.feed_metrics.items()
                            if type(v) in (int, float)
                        },
                        "errors": dict(metrics),
                        "replay_incomplete": tape.stopped,
                        **experiment.summary(),
                    }
                    atomic(folder / "status.json", status)
                    atomic(folder / "lots.json", experiment.lots)
                    tape.record("marks", now, runtime.market.marks)
                    last_save = now
                if now >= deadline and not pools:
                    break
                await asyncio.sleep(0.1)
            status.update(at=time.time(), phase="complete", **experiment.summary())
            atomic(folder / "status.json", status)
            atomic(
                folder / "COMPLETE.json",
                {"at": time.time(), "transactions_sent": 0, **experiment.summary()},
            )
        except BaseException as e:
            atomic(
                folder / "INTERRUPTED.json",
                {"at": time.time(), "error_type": type(e).__name__},
            )
            raise
        finally:
            runtime.running = False
            if fetch:
                jobs.append(fetch)
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--folder", type=Path, required=True)
    args = p.parse_args()
    if not 0 < args.seconds <= 3600:
        p.error("Entry window must be 0..3600 seconds")
    try:
        asyncio.run(run(args.folder, args.seconds))
    except Exception as e:
        print(json.dumps({"error_type": type(e).__name__}), flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
