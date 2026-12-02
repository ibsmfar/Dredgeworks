import asyncio, json, unittest
from types import SimpleNamespace
from zeta.execution.transport import targeted_stream
from zeta.execution.market import PUMP, PROGRAM
from test_market import transaction, migration, buy, POOL


class Socket:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.requests = []
        self.next_sid = 100
        self.pool_sid = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def send_json(self, request):
        self.requests.append(request)
        if request["method"] == "transactionSubscribe":
            self.next_sid += 1
            sid = self.next_sid
            if "accountInclude" in request["params"][0]:
                self.pool_sid = sid
            await self.queue.put({"id": request["id"], "result": sid})
            if self.pool_sid == sid:
                await self.queue.put(
                    {
                        "params": {
                            "subscription": sid,
                            "result": {
                                "slot": 11,
                                "transactionIndex": 1,
                                "transaction": transaction("swap", [(PROGRAM, buy())]),
                            },
                        }
                    }
                )
        else:
            await self.queue.put({"id": request["id"], "result": True})

    async def receive(self):
        return SimpleNamespace(
            type=SimpleNamespace(name="TEXT"), data=json.dumps(await self.queue.get())
        )


class Session:
    def __init__(self, ws):
        self.ws = ws

    def ws_connect(self, *args, **kwargs):
        return self.ws


class TargetedTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_add_pool_and_expiry_without_broad_subscription(self):
        ws = Socket()
        watched = {}
        metrics = {}
        # First server subscription ID is 101; simulate an authenticated graduation.
        await ws.queue.put(
            {
                "params": {
                    "subscription": 101,
                    "result": {
                        "slot": 10,
                        "transactionIndex": 1,
                        "transaction": transaction("grad", [(PUMP, migration())]),
                    },
                }
            }
        )
        # ACK must precede the notification.
        first = ws.queue.get_nowait()
        feed = targeted_stream(Session(ws), "test", lambda: watched, metrics)
        task = asyncio.create_task(feed.__anext__())
        await asyncio.sleep(0)
        await ws.queue.put(first)
        event = await asyncio.wait_for(task, 1)
        self.assertEqual(event["_zeta_activation_gap_pools"], [POOL])
        watched[POOL] = {}
        swap = await asyncio.wait_for(feed.__anext__(), 1)
        self.assertEqual(swap["transaction"]["transaction"]["signatures"][0], "swap")
        self.assertEqual(
            ws.requests[0]["params"][0]["accountRequired"], [PUMP, PROGRAM]
        )
        self.assertEqual(ws.requests[1]["params"][0]["accountInclude"], [POOL])
        self.assertEqual(metrics["pool_acks"], 1)
        del watched[POOL]
        task = asyncio.create_task(feed.__anext__())
        await asyncio.sleep(0.01)
        self.assertEqual(ws.requests[-1]["method"], "transactionUnsubscribe")
        self.assertEqual(metrics["active_pool_subscriptions"], 0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await feed.aclose()

    async def test_provider_error_is_sanitized(self):
        ws = Socket()
        await ws.queue.put({"error": {"message": "credential-like-provider-payload"}})
        feed = targeted_stream(Session(ws), "test", lambda: {})
        with self.assertRaisesRegex(
            RuntimeError, "Targeted subscription rejected"
        ) as error:
            await feed.__anext__()
        self.assertNotIn("credential-like", str(error.exception))
        await feed.aclose()

    async def test_provider_code_preserved_without_provider_message(self):
        from zeta.execution.diagnostics import diagnostic

        ws = Socket()
        await ws.queue.put({"error": {"code": -32005, "message": "secret-api-key"}})
        feed = targeted_stream(Session(ws), "test", lambda: {})
        try:
            await feed.__anext__()
        except RuntimeError as exc:
            d = diagnostic(exc)
            self.assertEqual(d["exception_chain"][0]["provider_code"], -32005)
            self.assertNotIn("secret-api-key", json.dumps(d))
        else:
            self.fail("Missing rejection")
        await feed.aclose()

    async def test_socket_close_code_preserved(self):
        from zeta.execution.diagnostics import diagnostic

        ws = Socket()
        ws.close_code = 1006

        async def receive():
            return SimpleNamespace(type=SimpleNamespace(name="CLOSED"))

        ws.receive = receive
        feed = targeted_stream(Session(ws), "test", lambda: {})
        try:
            await feed.__anext__()
        except RuntimeError as exc:
            self.assertEqual(diagnostic(exc)["exception_chain"][0]["close_code"], 1006)
        else:
            self.fail("Missing close failure")
        await feed.aclose()
