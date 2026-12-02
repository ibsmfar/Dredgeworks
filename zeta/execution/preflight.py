"""Bounded read-only connectivity probe; never builds, signs or sends a trade."""

import asyncio, json, time, os
from pathlib import Path
import aiohttp
from .config import wallet, api_key, env_file, ROOT, HOME
from .transport import RPC, stream
from .market import MIGRATION


async def probe():
    w = wallet()
    key = api_key()
    result = {"at": time.time(), "wallet": str(w.pubkey()), "sent_transactions": 0}
    folder = HOME / "execution/runtime"
    folder.mkdir(parents=True, exist_ok=True)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=10),
        connector=aiohttp.TCPConnector(
            ssl=__import__("ssl").create_default_context(
                cafile=__import__("certifi").where()
            )
        ),
    ) as session:
        rpc = RPC(session, key)
        try:
            b = (
                await rpc.call(
                    "getBalance", [str(w.pubkey()), {"commitment": "confirmed"}]
                )
            )["value"]
            result["balance_lamports"] = b
            pin = folder / "funding.json"
            if not pin.exists():
                budget = b // 2
                with pin.open("x") as f:
                    json.dump(
                        {
                            "wallet": str(w.pubkey()),
                            "initial_balance_lamports": b,
                            "protected_lamports": b - budget,
                            "pilot_lamports": budget,
                            "trading_lamports": budget * 2 // 3,
                            "fee_lamports": budget - budget * 2 // 3,
                            "at": time.time(),
                        },
                        f,
                        indent=2,
                    )
            saved = json.loads(pin.read_text())
            if saved["wallet"] != str(w.pubkey()):
                raise ValueError("Funding wallet mismatch")
            result["funding"] = saved
        except Exception as e:
            result["rpc_error"] = type(e).__name__
        # Explicit subscription ACK, not waiting for a rare migration event.
        from urllib.parse import quote

        try:
            async with session.ws_connect(
                "wss://atlas-mainnet.helius-rpc.com/?api-key=" + quote(key, safe=""),
                heartbeat=10,
            ) as ws:
                await ws.send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "transactionSubscribe",
                        "params": [
                            {
                                "accountInclude": [MIGRATION],
                                "failed": False,
                                "vote": False,
                            },
                            {
                                "commitment": "processed",
                                "encoding": "jsonParsed",
                                "transactionDetails": "full",
                                "maxSupportedTransactionVersion": 1,
                            },
                        ],
                    }
                )
                ack = await asyncio.wait_for(ws.receive_json(), 5)
                result["enhanced_wss_v1_subscription_accepted"] = (
                    "result" in ack and not ack.get("error")
                )
                if ack.get("error"):
                    result["subscription_error_code"] = ack["error"].get("code")
        except Exception as e:
            result["wss_error"] = type(e).__name__
        try:
            from .paper_probe import Prices

            result["sol_usd"] = await Prices(session).fx()
            result["price_source"] = "coinbase_spot"
        except Exception as e:
            result["price_error"] = type(e).__name__
    (folder / "preflight.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(probe())
