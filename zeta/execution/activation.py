"""Bounded subscribe-first catch-up. Historical rows never authorize entries."""

import asyncio
import json
from .transport import RPC, targeted_stream
from .versions import MAX_TRANSACTION_VERSION

MAX_BYTES = 32 * 1024 * 1024
MAX_EVENTS = 2000
MAX_PAGES = 4
TIMEOUT = 30
MAX_ATTEMPTS = 3


class HistoryNotReady(RuntimeError):
    """Observed transactions are not yet present in the address index."""


def identity(event):
    return event["transaction"]["transaction"]["signatures"][0]


def order(event):
    values = (event["slot"], event.get("transactionIndex"))
    if any(type(v) is not int or v < 0 for v in values):
        raise RuntimeError("Catch-up requires chain transaction order")
    return values


async def history(rpc, pool, graduation, end=None):
    """Freeze an upper slot after ACK; wait for confirmation, exhaust all pages."""
    start = order(graduation)[0]
    if end is None:
        reported = await rpc.call("getSlot", [{"commitment": "processed"}])
        if type(reported) is not int or reported < 0:
            raise RuntimeError("Catch-up invalid RPC slot")
        # WSS and HTTP can observe different tips. The graduation itself is
        # evidence of this slot; wait for confirmation rather than reject it.
        end = max(start, reported)
    while await rpc.call("getSlot", [{"commitment": "confirmed"}]) < end:
        await asyncio.sleep(0.2)
    events = []
    tokens = set()
    token = None
    size = 0
    for _ in range(MAX_PAGES):
        options = {
            "transactionDetails": "full",
            "encoding": "jsonParsed",
            "commitment": "confirmed",
            "maxSupportedTransactionVersion": MAX_TRANSACTION_VERSION,
            "minContextSlot": end,
            "sortOrder": "asc",
            "limit": 1000,
            "filters": {"slot": {"gte": start, "lte": end}, "status": "succeeded"},
        }
        if token:
            options["paginationToken"] = token
        # Different RPC backends may lag the getSlot backend. Preserve the
        # same bound/page and retry only MinContextSlotNotReached (-32016).
        for attempt in range(6):
            try:
                result = await rpc.call("getTransactionsForAddress", [pool, options])
                break
            except RuntimeError as exc:
                if (
                    str(exc) != "RPC error -32016: getTransactionsForAddress"
                    or attempt == 5
                ):
                    raise
                await asyncio.sleep(0.25 * (2**attempt))
        rows = result["data"]
        size += len(json.dumps(rows).encode())
        if size > MAX_BYTES or len(events) + len(rows) > MAX_EVENTS:
            raise RuntimeError("Catch-up history limit exceeded")
        for tx in rows:
            event = {
                "slot": tx["slot"],
                "transactionIndex": tx.get("transactionIndex"),
                "transaction": tx,
            }
            if not start <= order(event)[0] <= end:
                raise RuntimeError("Catch-up returned out-of-range history")
            events.append(event)
        token = result.get("paginationToken")
        if not token or not rows:
            break
        if token in tokens:
            raise RuntimeError("Catch-up pagination did not advance")
        tokens.add(token)
    else:
        raise RuntimeError("Catch-up page limit exceeded")
    return end, events


def merge(graduation, end, events, buffer):
    confirmed = {identity(e): e for e in events}
    observed = [graduation] + buffer
    for event in observed:
        if order(event)[0] <= end:
            other = confirmed.get(identity(event))
            if other is None:
                raise HistoryNotReady("Catch-up overlap missing")
            if order(other) != order(event):
                raise RuntimeError("Catch-up overlap changed")
    unique = dict(confirmed)
    for event in buffer:
        if order(event)[0] > end:
            unique[identity(event)] = event
    rows = sorted(unique.values(), key=order)
    if len({order(e) for e in rows}) != len(rows):
        raise RuntimeError("Catch-up chain order conflict")
    return rows


async def activated_stream(session, key, watched_pools, metrics=None):
    """Keep receiving while four bounded historical reads run in parallel.

    Any failure leaves that coin entry-disabled. Reconnect recovery is exit-only;
    this bootstrap is only for newly observed graduations, never old positions.
    """
    metrics = {} if metrics is None else metrics
    source = targeted_stream(
        session, key, watched_pools, metrics, activation_notifications=True
    )
    rpc = RPC(session, key)
    pending = {}
    semaphore = asyncio.Semaphore(4)
    read = None

    def count(name, n=1):
        metrics[name] = metrics.get(name, 0) + n

    async def fetch(pool, p):
        async def bounded():
            async with semaphore:
                end = None
                for attempt in range(MAX_ATTEMPTS):
                    end, events = await history(rpc, pool, p["graduation"], end=end)
                    try:
                        merge(p["graduation"], end, events, p["buffer"])
                    except HistoryNotReady:
                        if attempt + 1 == MAX_ATTEMPTS:
                            raise
                        count("activation_history_retries")
                        await asyncio.sleep(0.5 * (2**attempt))
                    else:
                        return end, events

        return await asyncio.wait_for(bounded(), TIMEOUT)

    try:
        read = asyncio.create_task(source.__anext__())
        while True:
            waiters = [read] + [p["task"] for p in pending.values() if p.get("task")]
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            # Drain completed reads first, so overlap already received is checked.
            if read.done():
                event = read.result()
                read = None
                ack = event.get("_zeta_pool_ack")
                if ack:
                    if ack in pending:
                        pending[ack]["task"] = asyncio.create_task(
                            fetch(ack, pending[ack])
                        )
                else:
                    for pool in event.get("_zeta_activation_gap_pools", []):
                        if len(pending) >= 32:
                            raise RuntimeError("Concurrent activation limit exceeded")
                        pending[pool] = {"graduation": event, "buffer": [], "bytes": 0}
                    pool = event.get("_zeta_pool")
                    if pool in pending:
                        p = pending[pool]
                        p["buffer"].append(event)
                        p["bytes"] += len(json.dumps(event).encode())
                        if (
                            len(p["buffer"]) > MAX_EVENTS
                            or sum(v["bytes"] for v in pending.values()) > MAX_BYTES
                        ):
                            raise RuntimeError("Activation buffer limit exceeded")
                        metrics["activation_buffer_peak_bytes"] = max(
                            metrics.get("activation_buffer_peak_bytes", 0),
                            sum(v["bytes"] for v in pending.values()),
                        )
                    else:
                        yield event
                read = asyncio.create_task(source.__anext__())
            for pool, p in list(pending.items()):
                task = p.get("task")
                if task is None or not task.done():
                    continue
                del pending[pool]
                try:
                    end, events = task.result()
                    rows = merge(p["graduation"], end, events, p["buffer"])
                except Exception as exc:
                    count("activation_failures")
                    failures = metrics.setdefault("activation_errors", [])
                    if len(failures) < 5:
                        reason = (
                            str(exc)
                            if type(exc) in (RuntimeError, HistoryNotReady)
                            and str(exc).startswith(("Catch-up ", "RPC "))
                            else type(exc).__name__
                        )
                        failures.append(
                            {
                                "pool": pool,
                                "graduation_slot": p["graduation"]["slot"],
                                "reason": reason,
                            }
                        )
                    continue  # Initial gap fence stays in place; no partial commit.
                count("activation_histories_completed")
                count("activation_history_transactions", len(rows))
                yield {"_zeta_activation_history": rows, "_zeta_pool": pool}
    finally:
        tasks = ([read] if read else []) + [
            p["task"] for p in pending.values() if p.get("task")
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await source.aclose()
