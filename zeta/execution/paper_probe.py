"""Five-minute production feed probe. No wallet loading, signing or submission.

Uses the real Market/Model/Runtime/Engine with a separate paper ledger and the
existing pinned funding amounts. Saves counters and at most three public source
transactions, never a bulk archive. Unresolved positions stay unresolved at stop.
"""

import asyncio, hashlib, json, ssl, time, resource
from collections import Counter, deque
from datetime import datetime, timezone
import aiohttp, certifi, numpy as np
from .config import HOME, ROOT, api_key, env_file, Settings, PILOT_LIMITS
from .activation import activated_stream
from .market import PROGRAM, MIGRATION, WSOL
from .model import Model
from .engine import Engine
from .ledger import Ledger
from .runtime import Runtime


class Prices:
    def __init__(self, session, key=None):
        self.session = session

    async def fx(self):
        from .direct_pumpswap import DirectPumpSwapBroker

        return await DirectPumpSwapBroker.fx(self)


def distribution(values):
    return (
        dict(
            zip(
                ("p50", "p95", "p99", "max"),
                map(float, np.percentile(values, [50, 95, 99, 100])),
            )
        )
        if values
        else None
    )


async def probe(seconds=300, costs=False, orders=False):
    if not 0 < seconds <= 300:
        raise ValueError("Probe bound must be at most 300 seconds")
    pin_path = HOME / "execution/runtime/funding.json"
    pin_bytes = pin_path.read_bytes()
    pin = json.loads(pin_bytes)
    folder = (
        HOME
        / "execution/evidence"
        / ("paper_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    )
    folder.mkdir(parents=True, exist_ok=False)
    source_hashes = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (HOME / "execution").glob("*.py")
    }
    (folder / "source_hashes.json").write_text(
        json.dumps(source_hashes, indent=2) + "\n"
    )
    ledger = Ledger(folder / "paper.sqlite")
    engine = Engine(ledger, Settings(**PILOT_LIMITS) if costs else Settings())
    engine.initialize(pin["initial_balance_lamports"], pin["wallet"], "paper")
    wire = {}
    stats = Counter()
    samples = []
    order_rows = []
    order_tasks = set()
    lag = deque(maxlen=10000)
    ages = deque(maxlen=10000)
    start = time.time()
    r = None
    tasks = []

    def summary():
        return {
            "started_at_utc": datetime.fromtimestamp(start, timezone.utc).isoformat(),
            "elapsed_seconds": time.time() - start,
            "mode": "paper",
            "unsigned_order_checks": order_rows,
            "cost_scenario": costs,
            "cost_assumptions": PILOT_LIMITS if costs else None,
            "transactions_signed": 0,
            "transactions_sent": 0,
            "network": wire,
            "probe": dict(stats),
            "market": dict(r.market.counts) if r else {},
            "runtime": dict(r.counts) if r else {},
            "coins": [
                {
                    "mint": c["mint"],
                    "pool": c["pool"],
                    "quote": c["quote"],
                    "start": c["start"],
                    "eligible": c["eligible"],
                }
                for c in r.market.coins.values()
            ]
            if r
            else [],
            "processing_seconds_last_10000": distribution(list(r.latencies))
            if r
            else None,
            "loop_lag_seconds": distribution(list(lag)),
            "block_age_seconds_coarse": distribution(list(ages)),
            "peak_rss_bytes_macos": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "paper_account": engine.summary(),
            "funding_unchanged": pin_path.read_bytes() == pin_bytes,
            "funding_sha256": hashlib.sha256(pin_bytes).hexdigest(),
            "limitations": [
                "Processed feed is not finalized history",
                "Targeted migration discovery and watched primary pools, not all venues",
                "New pool activation requires verified catch-up before entries",
                "Only frozen-model SOL pools eligible",
                "Paper fills use marks, omit execution delay/slippage; optional cost scenario charges fee ceiling per fill and setup ceiling once per mint, not measured costs",
                "Unknown layouts rejected; no prefix truncation",
                "Five minutes cannot verify a twelve-hour lifetime or timeout for late entries",
            ],
        }

    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=10),
            connector=aiohttp.TCPConnector(
                ssl=ssl.create_default_context(cafile=certifi.where())
            ),
        ) as session:
            prices = Prices(session)
            runtime_type = Runtime
            if orders:
                from solders.pubkey import Pubkey
                from .direct_pumpswap import DirectPumpSwapBroker as Broker
                from .transport import RPC

                class PublicOnly:
                    def pubkey(self):
                        return Pubkey.from_string(pin["wallet"])

                checked_broker = Broker(
                    session,
                    RPC(session, api_key()),
                    PublicOnly(),
                    None,
                    Settings(**PILOT_LIMITS),
                )

                class TimedRuntime(Runtime):
                    next_check = 0

                    def launch(self, id, side):
                        if (
                            side == "buy"
                            and time.monotonic() >= self.next_check
                            and not order_tasks
                            and len(order_rows) < 20
                        ):
                            self.next_check = time.monotonic() + 10
                            position = dict(self.engine.state["positions"][id])

                            async def check():
                                row = {
                                    "position": id,
                                    "mint": position["mint"],
                                    "side": "buy",
                                    "scope": "unsigned_mainnet_simulation",
                                }
                                order_rows.append(row)
                                started = time.perf_counter()
                                try:
                                    built = await checked_broker.build_unsigned(
                                        position, "buy"
                                    )
                                    row.update(
                                        ok=True,
                                        simulation=built["simulation"],
                                        quote=built["quote"],
                                    )
                                except Exception as exc:
                                    # Only locally generated, known sanitized broker errors.
                                    row.update(
                                        ok=False,
                                        error=str(exc)
                                        if type(exc) in (ValueError, RuntimeError)
                                        else type(exc).__name__,
                                    )
                                finally:
                                    row["build_seconds"] = time.perf_counter() - started
                                    row["signal_age_seconds"] = (
                                        time.time() - position["signal_received_at"]
                                    )
                                    row["within_signal_limit"] = (
                                        row.get("ok", False)
                                        and row["signal_age_seconds"]
                                        <= self.engine.settings.max_signal_age_seconds
                                    )

                            task = asyncio.create_task(check())
                            order_tasks.add(task)
                            task.add_done_callback(order_tasks.discard)
                        super().launch(id, side)

                runtime_type = TimedRuntime
            r = runtime_type(
                engine,
                Model(),
                prices,
                session,
                api_key(),
                paper=True,
                paper_costs=costs,
            )
            r.fx = await prices.fx()
            r.fx_at = time.time()
            engine.entries_enabled = True
            start = time.time()
            deadline = start + seconds

            async def heartbeat():
                while True:
                    target = time.monotonic() + 1
                    await asyncio.sleep(1)
                    lag.append(max(0, time.monotonic() - target))
                    if int(time.time() - start) // 15 > stats["checkpoints"]:
                        stats["checkpoints"] += 1
                        (folder / "progress.json").write_text(
                            json.dumps(summary(), indent=2) + "\n"
                        )
                        print(
                            json.dumps(
                                {
                                    "elapsed": round(time.time() - start),
                                    "market": dict(r.market.counts),
                                    "runtime": dict(r.counts),
                                }
                            ),
                            flush=True,
                        )

            tasks = [
                asyncio.create_task(r.timer_loop()),
                asyncio.create_task(r.price_loop()),
                asyncio.create_task(heartbeat()),
            ]
            feed = activated_stream(session, r.key, lambda: r.market.coins, wire)
            try:
                while time.time() < deadline:
                    event = await asyncio.wait_for(
                        feed.__anext__(), max(0.001, deadline - time.time())
                    )
                    stats["notifications"] += 1
                    if type(event.get("transactionIndex")) is int:
                        stats["with_transaction_index"] += 1
                    bt = event.get("transaction", {}).get("blockTime")
                    if bt is not None:
                        ages.append(time.time() - bt)
                    old_grads = r.market.counts["graduations"]
                    old_errors = r.market.counts["decode_errors"]
                    bad = False
                    try:
                        r.process_event(event)
                    except (ValueError, KeyError, OverflowError):
                        r.market.disconnected()
                        stats["unscoped_data_errors"] += 1
                        bad = True
                    if (
                        "transaction" in event
                        and len(samples) < 3
                        and (
                            bad
                            or r.market.counts["graduations"] > old_grads
                            or r.market.counts["decode_errors"] > old_errors
                        )
                    ):
                        samples.append(event)
                    for task in tasks:
                        if task.done():
                            task.result()
            except asyncio.TimeoutError:
                stats["time_bound_reached"] = 1
            finally:
                await feed.aclose()
                r.running = False
                for task in tasks + list(r.tasks.values()) + list(order_tasks):
                    task.cancel()
                await asyncio.gather(
                    *tasks,
                    *list(r.tasks.values()),
                    *list(order_tasks),
                    return_exceptions=True,
                )
    except (Exception, asyncio.CancelledError) as exc:
        stats["stopped_" + type(exc).__name__] += 1
    finally:
        result = summary()
        (folder / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        (folder / "public_samples.json").write_text(json.dumps(samples) + "\n")
        ledger.close()
        print(json.dumps({"artifact": str(folder), "result": result}), flush=True)
    return folder


if __name__ == "__main__":
    asyncio.run(probe())
