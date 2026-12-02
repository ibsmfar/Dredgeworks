"""Bounded read-only feed capture: retain at most three unknown public events."""

import asyncio, base64, json, ssl, time
from collections import Counter
from pathlib import Path
import aiohttp, certifi
from .config import api_key, HOME
from .transport import targeted_stream
from .market import migrations
from .pump_events import PROGRAM, EVENT_CPI_PREFIX, decode_event
from .base58 import b58decode


async def probe():
    counts = Counter()
    samples = []
    started = time.time()
    watched = {}
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            ssl=ssl.create_default_context(cafile=certifi.where())
        )
    ) as session:
        feed = targeted_stream(session, api_key(), lambda: watched)
        try:
            while counts["transactions"] < 100 and time.time() - started < 30:
                event = await asyncio.wait_for(
                    feed.__anext__(), max(0.01, 30 - (time.time() - started))
                )
                counts["transactions"] += 1
                tx = event["transaction"]
                for migration in migrations(tx):
                    watched[migration["pool"]] = migration
                for group in tx["meta"].get("innerInstructions") or []:
                    for ix in group["instructions"]:
                        if ix.get("programId") != PROGRAM or not ix.get("data"):
                            continue
                        data = b58decode(ix["data"])
                        if not data.startswith(EVENT_CPI_PREFIX):
                            continue
                        raw = data[8:]
                        try:
                            decoded = decode_event(raw)
                            if decoded:
                                counts[decoded["event"] + ":" + str(len(raw))] += 1
                        except ValueError:
                            counts["decode_errors"] += 1
                            if len(samples) < 3:
                                samples.append(
                                    {
                                        "signature": tx["transaction"]["signatures"][0],
                                        "slot": event["slot"],
                                        "payload_base64": base64.b64encode(
                                            raw
                                        ).decode(),
                                        "length": len(raw),
                                    }
                                )
        except asyncio.TimeoutError:
            counts["time_bound"] = 1
        finally:
            await feed.aclose()
    result = {
        "at": started,
        "seconds": time.time() - started,
        "counts": dict(counts),
        "unknown_samples": samples,
        "transactions_sent": 0,
    }
    path = HOME / "execution/evidence/20261005_validation/schema_probe.json"
    with path.open("x") as f:
        json.dump(result, f, indent=2)
    print(
        json.dumps(
            {
                "seconds": result["seconds"],
                "counts": result["counts"],
                "samples": len(samples),
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(probe())
