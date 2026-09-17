"""Fetch narrow raw evidence for microscopic-volume mark jumps, not whole days."""
import json
from pathlib import Path

from probe_pump_migrations_helius import get_api_key, post_json, rpc_url
from .corpus_queue import atomic_json
from .pumpswap_events import transaction_events


def main():
    root = Path("data/rl_coin_agent_v5/price_flag_evidence")
    seeds = {r["mint"]: r for r in json.loads(Path(
        "data/rl_coin_agent_v2/historical/repair_round1_plan.json").read_text())["candidates_detail"]}
    screen = json.loads(Path("data/rl_coin_agent_v5/audits/price_screen_175.json").read_text())
    results = []
    for store in screen["results"]:
        for campaign in store["flagged_campaigns"]:
            flag = campaign["flags"].get("large_jump_with_under_one_cent_five_second_volume")
            if not flag:
                continue
            mint = campaign["mint"]
            pool = seeds[mint]["pool"]
            for example in flag["examples"]:
                epoch = example["timestamp_ms"] // 1000
                options = {"transactionDetails": "full", "sortOrder": "asc", "limit": 100,
                    "commitment": "finalized", "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
                    "filters": {"blockTime": {"gte": epoch - 5, "lt": epoch + 2},
                                "status": "succeeded", "tokenTransfer": {"mint": mint}}}
                transactions = []
                token = None
                for page in range(10):
                    target = root / f"{mint}-{epoch}-{page}.json"
                    if target.exists():
                        result = json.loads(target.read_text())
                    else:
                        key = get_api_key()
                        if not key:
                            raise RuntimeError("Helius key not loaded")
                        response = post_json(rpc_url(key), {"jsonrpc": "2.0", "id": 1,
                            "method": "getTransactionsForAddress", "params": [pool, options]}, 30)
                        if response.get("error") or not isinstance(response.get("result"), dict):
                            raise RuntimeError("RPC did not return a valid transaction page")
                        result = response["result"]
                        atomic_json(target, result)
                    transactions.extend(result.get("data") or [])
                    next_token = result.get("paginationToken")
                    if not next_token:
                        break
                    if next_token == token:
                        raise RuntimeError("repeated pagination token")
                    token = options["paginationToken"] = next_token
                else:
                    raise RuntimeError("narrow diagnostic unexpectedly exceeded ten pages")
                trades = []
                for tx in transactions:
                    for event in transaction_events(tx):
                        if event.get("pool") != pool or event["event"] not in {"BuyEvent", "SellEvent"}:
                            continue
                        keys = ("event", "base_amount_in", "base_amount_out", "quote_amount_in", "quote_amount_out")
                        trades.append({"epoch": tx["blockTime"],
                            "signature": tx["transaction"]["signatures"][0],
                            "event": {k: event[k] for k in keys if k in event}})
                record = {"mint": mint, "flag": example, "raw_transactions": len(transactions), "trades": trades}
                results.append(record)
                print(json.dumps(record), flush=True)
    atomic_json(root / "inspection.json", {"results": results})


if __name__ == "__main__":
    main()
