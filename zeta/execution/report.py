"""Read-only execution report; missing observations stay missing."""

import json, sqlite3
from pathlib import Path
import numpy as np


def report(path):
    if not Path(path).exists():
        raise ValueError("No execution ledger")
    db = sqlite3.connect("file:" + str(Path(path).resolve()) + "?mode=ro", uri=True)
    from .ledger import load_state

    s = load_state(db)
    events = [
        (k, json.loads(d))
        for k, d in db.execute("select kind,data from events order by id")
    ]
    db.close()
    fills = [d for k, d in events if k == "fill"]
    measure = [f["measurements"] for f in fills]

    def distribution(name):
        x = [m[name] for m in measure if m.get(name) is not None]
        return (
            {
                "n": len(x),
                "median": float(np.median(x)),
                "p95": float(np.quantile(x, 0.95)),
                "p99": float(np.quantile(x, 0.99)),
            }
            if x
            else {"n": 0}
        )

    flows = []
    fees = 0
    for f in fills:
        usd = f["quote_lamports"] / 1e9 * f["usd_per_sol"]
        flows.append(-usd if f["side"] == "buy" else usd)
        fees += f["fee_lamports"] / 1e9 * f["usd_per_sol"]
    return {
        "mode": s["mode"],
        "closed_positions": sum(
            p["state"] == "CLOSED" for p in s["positions"].values()
        ),
        "cash_lamports": s["cash"],
        "fees_spent_lamports": s["fees_spent"],
        "setup_locked_lamports": s["setup_locked"],
        "gross_realized_pnl_lamports": s["gross_pnl_lamports"],
        "trade_cash_flow_usd": sum(flows),
        "successful_order_fees_usd": fees,
        "note": "Trade cash flow includes open-position purchases; it is not realized PnL. Failed-order fees are included in total lamport fee accounting.",
        "slippage_bps": distribution("quote_to_fill_slippage_bps"),
        "submission_to_observed_fill_seconds": distribution(
            "submitted_to_observed_seconds"
        ),
        "skips": s["skips"],
        "alerts": s["alerts"],
        "positions": list(s["positions"].values()),
    }
