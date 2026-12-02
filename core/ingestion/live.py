"""Read transport with sanitized errors and explicit version support."""

import asyncio, json
from urllib.parse import quote
from core.decoding.transactions import MAX_TRANSACTION_VERSION, normalize


class FeedError(RuntimeError):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = {
            k: v
            for k, v in details.items()
            if k in ("close_code", "provider_code", "http_status") and type(v) is int
        }


class RPC:
    def __init__(self, session, key):
        self.session = session
        self.url = "https://mainnet.helius-rpc.com/?api-key=" + quote(key, safe="")

    async def call(self, method, params):
        try:
            async with self.session.post(
                self.url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            ) as r:
                if r.status != 200:
                    raise RuntimeError("RPC HTTP status " + str(r.status))
                data = await r.json()
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError("RPC transport failure: " + method) from None
        if data.get("error"):
            raise RuntimeError(
                "RPC error " + str(data["error"].get("code")) + ": " + method
            )
        return data["result"]

    async def transaction(self, signature):
        return await self.call(
            "getTransaction",
            [
                signature,
                {
                    "encoding": "jsonParsed",
                    "commitment": "confirmed",
                    "maxSupportedTransactionVersion": MAX_TRANSACTION_VERSION,
                },
            ],
        )


async def stream(session, key, accounts, metrics=None):
    """Caller must invalidate history on reconnect; never silently bridge a gap."""
    url = "wss://atlas-mainnet.helius-rpc.com/?api-key=" + quote(key, safe="")
    try:
        async with session.ws_connect(
            url, heartbeat=15, max_msg_size=8 * 1024 * 1024
        ) as ws:
            await ws.send_json(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "transactionSubscribe",
                    "params": [
                        {"accountInclude": accounts, "failed": False, "vote": False},
                        {
                            "commitment": "processed",
                            "encoding": "jsonParsed",
                            "transactionDetails": "full",
                            "maxSupportedTransactionVersion": MAX_TRANSACTION_VERSION,
                        },
                    ],
                }
            )
            async for msg in ws:
                if msg.type.name != "TEXT":
                    if msg.type.name in ("CLOSE", "CLOSED", "ERROR"):
                        break
                    continue
                data = json.loads(msg.data)
                if metrics is not None:
                    metrics["messages"] = metrics.get("messages", 0) + 1
                    metrics["text_bytes"] = metrics.get("text_bytes", 0) + len(
                        msg.data.encode("utf-8")
                    )
                if data.get("error"):
                    raise RuntimeError(
                        "Stream subscription rejected; check plan/version support"
                    )
                if "params" in data:
                    yield data["params"]["result"]
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError(
            "Stream disconnected; coin histories must be resynchronized"
        ) from None
    raise RuntimeError("Stream ended; coin histories must be resynchronized")


async def targeted_stream(
    session,
    key,
    watched_pools,
    *,
    discovery_accounts,
    discover_pools,
    metrics=None,
    activation_notifications=False,
):
    """Subscribe to discovery accounts and the caller's current set of pools.

    discover_pools extracts pool addresses from a normalized discovery transaction.
    The caller updates watched_pools after each event and reconciles any swaps
    missed before a new subscription was acknowledged.
    """
    import time

    metrics = {} if metrics is None else metrics

    def count(name, n=1):
        metrics[name] = metrics.get(name, 0) + n

    url = "wss://atlas-mainnet.helius-rpc.com/?api-key=" + quote(key, safe="")
    options = {
        "commitment": "processed",
        "encoding": "jsonParsed",
        "transactionDetails": "full",
        "maxSupportedTransactionVersion": MAX_TRANSACTION_VERSION,
    }
    request_id = 0
    pending = {}
    active = {}
    started = {}
    discovery_id = None
    try:
        async with session.ws_connect(
            url, heartbeat=15, max_msg_size=8 * 1024 * 1024
        ) as ws:

            async def subscribe(pool=None):
                nonlocal request_id
                request_id += 1
                pending[request_id] = ("subscribe", pool, time.monotonic())
                filt = {"failed": False, "vote": False}
                if pool is None:
                    filt["accountRequired"] = list(discovery_accounts)
                else:
                    filt["accountInclude"] = [pool]
                await ws.send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "method": "transactionSubscribe",
                        "params": [filt, options],
                    }
                )
                count("subscription_requests")

            async def unsubscribe(sid):
                nonlocal request_id
                request_id += 1
                pending[request_id] = ("unsubscribe", sid, time.monotonic())
                await ws.send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "method": "transactionUnsubscribe",
                        "params": [sid],
                    }
                )
                count("unsubscribe_requests")

            await subscribe()
            while True:
                wanted = set(watched_pools())
                inflight = {
                    v[1]
                    for v in pending.values()
                    if v[0] == "subscribe" and v[1] is not None
                }
                # Explicitly fail rather than silently omit pools at a provider limit.
                if len(wanted) > 900:
                    raise FeedError(
                        "Pool subscription capacity requires sharding before more entries"
                    )
                for pool, sid in list(active.items()):
                    if pool not in wanted:
                        del active[pool]
                        await unsubscribe(sid)
                        count("pools_expired")
                for pool in wanted - set(active) - inflight:
                    started[pool] = time.monotonic()
                    await subscribe(pool)
                metrics["active_pool_subscriptions"] = len(active)
                metrics["max_pool_subscriptions"] = max(
                    metrics.get("max_pool_subscriptions", 0), len(active)
                )
                if any(time.monotonic() - v[2] > 10 for v in pending.values()):
                    raise FeedError("Subscription acknowledgement timed out")
                try:
                    msg = await asyncio.wait_for(ws.receive(), 1)
                except asyncio.TimeoutError:
                    continue
                if msg.type.name != "TEXT":
                    if msg.type.name in ("CLOSE", "CLOSED", "ERROR"):
                        raise FeedError(
                            "WebSocket closed or errored",
                            close_code=getattr(ws, "close_code", None),
                        )
                    continue
                count("messages")
                count("text_bytes", len(msg.data.encode("utf-8")))
                data = json.loads(msg.data)
                if data.get("error"):
                    raise FeedError(
                        "Targeted subscription rejected; check provider limits",
                        provider_code=data["error"].get("code"),
                    )
                if "id" in data:
                    request = pending.pop(data["id"], None)
                    if request is None:
                        raise FeedError("Unexpected subscription response")
                    kind, pool, sent = request
                    if kind == "unsubscribe":
                        if data.get("result") is not True:
                            raise FeedError("Unsubscribe rejected")
                        count("unsubscribe_acks")
                        continue
                    sid = data.get("result")
                    if type(sid) is not int:
                        raise FeedError("Invalid subscription ID")
                    if pool is None:
                        discovery_id = sid
                        count("discovery_acks")
                    elif pool in watched_pools():
                        active[pool] = sid
                        count("pool_acks")
                        delay = time.monotonic() - started.pop(pool, sent)
                        metrics["max_activation_seconds"] = max(
                            metrics.get("max_activation_seconds", 0), delay
                        )
                        if activation_notifications:
                            yield {"_feed_pool_ack": pool}
                    else:
                        await unsubscribe(sid)
                    continue
                params = data.get("params")
                if not params:
                    continue
                sid = params.get("subscription")
                event = params["result"]
                if sid == discovery_id:
                    count("discovery_notifications")
                    tx = normalize(event["transaction"])
                    found = (
                        list(discover_pools(tx))
                        if tx["meta"].get("err") is None
                        else []
                    )
                    if not found:
                        count("discovery_non_migrations")
                        continue
                    new = [pool for pool in found if pool not in watched_pools()]
                    # Runtime registers these pools immediately after this yield;
                    # the next iteration sends subscriptions before another read.
                    event = {**event, "_feed_activation_gap_pools": new}
                    count("graduation_events", len(found))
                elif sid in active.values():
                    count("pool_notifications")
                    event = {
                        **event,
                        "_feed_pool": next(p for p, s in active.items() if s == sid),
                    }
                else:
                    count("late_unsubscribed_notifications")
                    continue
                event["_feed_received_at"] = time.time()
                yield event
    except RuntimeError:
        raise
    except Exception as exc:
        raise FeedError(
            "Targeted stream disconnected; histories require reconciliation",
            http_status=getattr(exc, "status", None),
        ) from exc
    raise FeedError("Targeted stream ended; histories require reconciliation")
