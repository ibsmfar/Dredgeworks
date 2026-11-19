"""Fetch small raw evidence samples; do not change decoding or training state."""
import json
from pathlib import Path

from probe_pump_migrations_helius import get_api_key, rpc_url, post_json
from .corpus_queue import atomic_json
from .pumpswap_events import transaction_events


def main():
    root = Path("data/rl_coin_agent_v5/decoder_evidence")
    seeds = {r["mint"]: r for r in json.loads(Path("data/rl_coin_agent_v2/historical/repair_round1_plan.json").read_text())["candidates_detail"]}
    result = []
    for path in sorted(Path("data/rl_coin_agent_v5/historical_expanded").glob("*.json")):
        for row in json.loads(path.read_text())["results"]:
            if row["status"] != "source_decode_repair_required":
                continue
            sig = row["errors"][0]["signature"]
            target = root / f"{sig}.json"
            if target.exists():
                tx = json.loads(target.read_text())
            else:
                key = get_api_key()
                if not key:
                    raise RuntimeError("Helius key not loaded")
                response = post_json(rpc_url(key), {"jsonrpc": "2.0", "id": 1,
                    "method": "getTransaction", "params": [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}]}, 30)
                tx = response.get("result")
                if tx is None:
                    raise RuntimeError(f"transaction unavailable: {sig}")
                atomic_json(target, tx)
            events = [e for e in transaction_events(tx) if e.get("pool") == seeds[row["mint"]]["pool"]]
            values = [{k: v for k, v in e.items() if k in {"event", "base_amount_in", "base_amount_out",
                "quote_amount_in", "quote_amount_out", "lp_fee", "protocol_fee", "coin_creator_fee",
                "lp_fee_basis_points", "protocol_fee_basis_points", "coin_creator_fee_basis_points"}}
                      for e in events if e["event"] in {"BuyEvent", "SellEvent"}]
            result.append({"mint": row["mint"], "signature": sig, "original_error": row["errors"][0]["error"],
                           "raw_path": str(target), "events": values, "transaction_succeeded": tx["meta"]["err"] is None})
            print(json.dumps(result[-1]), flush=True)
    atomic_json(root / "inspection.json", {"results": result})


if __name__ == "__main__":
    main()
