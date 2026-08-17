from __future__ import annotations

import argparse
import contextlib
import json
import signal
import socket
import sqlite3
import statistics
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .db import connect_read_only
from .harvest_matrix import load_prior_outcomes
from .paper import DEFAULT_WALLET


@dataclass(frozen=True)
class ReserveState:
    observed_at_ms: int
    quote_reserve_sol: float
    token_reserve_raw: float
    complete: bool

    @property
    def price(self) -> float:
        return self.quote_reserve_sol / self.token_reserve_raw


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at_ms INTEGER NOT NULL,
    main_db TEXT NOT NULL,
    watcher_db TEXT NOT NULL,
    config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    run_id TEXT NOT NULL,
    mint TEXT NOT NULL,
    launch_ms INTEGER NOT NULL,
    wallet_buy_ms INTEGER NOT NULL,
    signal_ms INTEGER NOT NULL,
    creator TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, mint)
);
CREATE TABLE IF NOT EXISTS positions (
    run_id TEXT NOT NULL,
    mint TEXT NOT NULL,
    stake_sol REAL NOT NULL,
    entry_ms INTEGER NOT NULL,
    entry_quote_reserve_sol REAL NOT NULL,
    entry_token_reserve_raw REAL NOT NULL,
    token_quantity_raw REAL NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (run_id, mint, stake_sol)
);
CREATE TABLE IF NOT EXISTS trades (
    run_id TEXT NOT NULL,
    mint TEXT NOT NULL,
    stake_sol REAL NOT NULL,
    entry_ms INTEGER NOT NULL,
    exit_signal_ms INTEGER NOT NULL,
    exit_ms INTEGER NOT NULL,
    exit_reason TEXT NOT NULL,
    entry_price REAL NOT NULL,
    exit_price REAL NOT NULL,
    gross_return REAL NOT NULL,
    modeled_cost_sol REAL NOT NULL,
    net_pnl_sol REAL NOT NULL,
    PRIMARY KEY (run_id, mint, stake_sol)
);
"""


def latest_reserve(main: sqlite3.Connection, mint: str) -> ReserveState | None:
    rows: list[ReserveState] = []
    snapshot = main.execute(
        """
        SELECT observed_at_ms, virtual_quote_reserves, virtual_token_reserves,
               complete
        FROM curve_snapshots
        WHERE mint = ? AND virtual_quote_reserves IS NOT NULL
        ORDER BY observed_at_ms DESC, slot DESC LIMIT 1
        """,
        (mint,),
    ).fetchone()
    if snapshot is not None:
        rows.append(
            ReserveState(
                int(snapshot["observed_at_ms"]),
                int(str(snapshot["virtual_quote_reserves"])) / 1_000_000_000,
                float(str(snapshot["virtual_token_reserves"])),
                bool(snapshot["complete"]),
            )
        )
    trade = main.execute(
        """
        SELECT r.observed_at_ms, t.virtual_quote_reserves, t.virtual_token_reserves
        FROM trades t CROSS JOIN raw_transactions r ON r.signature = t.signature
        WHERE t.mint = ?
        ORDER BY r.observed_at_ms DESC, t.slot DESC,
                 COALESCE(t.transaction_index, 999999) DESC, t.log_index DESC
        LIMIT 1
        """,
        (mint,),
    ).fetchone()
    if trade is not None:
        rows.append(
            ReserveState(
                int(trade["observed_at_ms"]),
                int(str(trade["virtual_quote_reserves"])) / 1_000_000_000,
                float(str(trade["virtual_token_reserves"])),
                False,
            )
        )
    return max(rows, key=lambda row: row.observed_at_ms) if rows else None


def creator_had_live_hit(
    main: sqlite3.Connection,
    creator: str,
    before_ms: int,
    threshold_usd: float,
    sol_usd: float,
) -> bool:
    prior = main.execute(
        """
        SELECT l.mint, l.virtual_quote_reserves, l.virtual_token_reserves
        FROM launches l CROSS JOIN raw_transactions r ON r.signature = l.signature
        WHERE l.creator = ? AND r.observed_at_ms < ?
        """,
        (creator, before_ms),
    ).fetchall()
    threshold_ratio = threshold_usd / (1_000_000 * sol_usd)
    for launch in prior:
        mint = str(launch["mint"])
        peak = int(str(launch["virtual_quote_reserves"])) / float(
            str(launch["virtual_token_reserves"])
        )
        trade_peak = main.execute(
            """
            SELECT MAX(CAST(t.virtual_quote_reserves AS REAL) /
                       CAST(t.virtual_token_reserves AS REAL))
            FROM trades t CROSS JOIN raw_transactions r ON r.signature = t.signature
            WHERE t.mint = ? AND r.observed_at_ms < ?
            """,
            (mint, before_ms),
        ).fetchone()[0]
        snapshot_peak = main.execute(
            """
            SELECT MAX(CAST(virtual_quote_reserves AS REAL) /
                       CAST(virtual_token_reserves AS REAL))
            FROM curve_snapshots
            WHERE mint = ? AND observed_at_ms < ?
            """,
            (mint, before_ms),
        ).fetchone()[0]
        peak = max(peak, float(trade_peak or 0), float(snapshot_peak or 0))
        if peak >= threshold_ratio:
            return True
    return False


def buy_quantity(stake_sol: float, state: ReserveState) -> float:
    invariant = state.quote_reserve_sol * state.token_reserve_raw
    return state.token_reserve_raw - invariant / (state.quote_reserve_sol + stake_sol)


def sell_value(token_quantity: float, state: ReserveState) -> float:
    invariant = state.quote_reserve_sol * state.token_reserve_raw
    return state.quote_reserve_sol - invariant / (
        state.token_reserve_raw + token_quantity
    )


def is_first_buy_for_mint(mint: str, seen_mints: set[str]) -> bool:
    if mint in seen_mints:
        return False
    seen_mints.add(mint)
    return True


def open_ledger(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger = sqlite3.connect(path)
    ledger.row_factory = sqlite3.Row
    ledger.execute("PRAGMA journal_mode = WAL")
    ledger.execute("PRAGMA busy_timeout = 5000")
    ledger.executescript(SCHEMA)
    return ledger


def live(args: argparse.Namespace) -> None:
    main = connect_read_only(args.main_db)
    watcher = connect_read_only(args.watcher_db)
    ledger = open_ledger(args.ledger_db)
    history = load_prior_outcomes(args.history_json)
    known_prior_15k = {
        creator
        for creator, rows in history.items()
        if any(peak >= args.deployer_threshold_usd for _launch_ms, peak in rows)
    }
    run_id = f"s1-live-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    started_ms = int(time.time() * 1000)
    config = {
        "wallet": args.wallet,
        "stakes_sol": args.stake_sol,
        "decision_seconds": 7.0,
        "entry_latency_seconds": 1.0,
        "exit_latency_seconds": 1.0,
        "hard_stop": 0.08,
        "trail_activation": 0.15,
        "trailing_drawdown": 0.15,
        "horizon_seconds": 60.0,
        "cost_rate": args.cost_rate,
        "deployer_threshold_usd": args.deployer_threshold_usd,
        "sol_usd": args.sol_usd,
    }
    ledger.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
        (
            run_id,
            started_ms,
            str(args.main_db.resolve()),
            str(args.watcher_db.resolve()),
            json.dumps(config, sort_keys=True),
        ),
    )
    ledger.commit()

    pending: dict[str, dict[str, object]] = {}
    # The target wallet can buy a mint more than once. Strategy 1 takes only
    # its first signal per mint, matching the ledger's one-candidate-per-mint
    # design and preventing accidental re-entry after a position closes.
    seen_mints: set[str] = set()
    # Cursor on SQLite insertion order, not the chain-observation timestamp.
    # Writer batching can commit an older observed_at_ms after a poll has
    # advanced wall-clock time; a timestamp cursor would silently skip it.
    cursor_rowid = int(
        watcher.execute("SELECT COALESCE(MAX(rowid), 0) FROM wallet_transactions").fetchone()[0]
    )
    stopping = False
    wake_socket: socket.socket | None = None
    if args.wake_addr:
        host, port = args.wake_addr.rsplit(":", 1)
        wake_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        wake_socket.bind((host, int(port)))
        wake_socket.settimeout(max(0.01, args.poll_ms / 1000))

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    print(json.dumps({"event": "started", "run_id": run_id, "config": config}))

    while not stopping:
        now = int(time.time() * 1000)
        wallet_events = watcher.execute(
            """
            SELECT p.mint, p.action, w.observed_at_ms AS buy_ms,
                   w.rowid AS watcher_rowid
            FROM pnl_events p JOIN wallet_transactions w USING(signature, wallet)
            WHERE p.wallet = ? AND w.rowid > ?
            ORDER BY w.rowid, p.mint
            """,
            (args.wallet, cursor_rowid),
        ).fetchall()
        if wallet_events:
            cursor_rowid = max(
                int(event["watcher_rowid"]) for event in wallet_events
            )
        for buy in wallet_events:
            if str(buy["action"]) != "buy":
                continue
            mint = str(buy["mint"])
            if not is_first_buy_for_mint(mint, seen_mints):
                continue
            pending[mint] = {
                "phase": "await_launch",
                "wallet_buy_ms": int(buy["buy_ms"]),
            }

        for mint, state in list(pending.items()):
            phase = str(state["phase"])
            if phase == "await_launch":
                launch = main.execute(
                    """
                    SELECT l.*, r.observed_at_ms AS launch_ms
                    FROM launches l CROSS JOIN raw_transactions r
                      ON r.signature = l.signature
                    WHERE l.mint = ?
                    """,
                    (mint,),
                ).fetchone()
                if launch is None:
                    continue
                state["launch"] = dict(launch)
                state["signal_ms"] = max(
                    int(state["wallet_buy_ms"]), int(launch["launch_ms"]) + 7_000
                )
                state["phase"] = "await_signal"
                phase = "await_signal"

            if phase == "await_signal" and now >= int(state["signal_ms"]):
                launch = state["launch"]
                creator = str(launch["creator"])
                reason = "accepted"
                if bool(launch["is_mayhem_mode"]):
                    reason = "mayhem"
                elif not (
                    creator in known_prior_15k
                    or creator_had_live_hit(
                        main,
                        creator,
                        int(launch["launch_ms"]),
                        args.deployer_threshold_usd,
                        args.sol_usd,
                    )
                ):
                    reason = "no_prior_15k_deployer"
                else:
                    recent_buy = main.execute(
                        """
                        SELECT COUNT(*)
                        FROM trades t CROSS JOIN raw_transactions r
                          ON r.signature = t.signature
                        WHERE t.mint = ? AND t.user != ? AND t.is_buy = 1
                          AND r.observed_at_ms > ? AND r.observed_at_ms <= ?
                        """,
                        (mint, args.wallet, int(state["signal_ms"]) - 1_000,
                         int(state["signal_ms"])),
                    ).fetchone()[0]
                    if int(recent_buy) == 0:
                        reason = "no_recent_non_target_buy"

                accepted = reason == "accepted"
                ledger.execute(
                    "INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        mint,
                        int(launch["launch_ms"]),
                        int(state["wallet_buy_ms"]),
                        int(state["signal_ms"]),
                        creator,
                        int(accepted),
                        reason,
                    ),
                )
                ledger.commit()
                print(json.dumps({"event": reason, "mint": mint}))
                if not accepted:
                    del pending[mint]
                    continue
                state["entry_due_ms"] = now + 1_000
                state["phase"] = "await_entry"
                phase = "await_entry"

            if phase == "await_entry" and now >= int(state["entry_due_ms"]):
                reserve = latest_reserve(main, mint)
                if reserve is None or reserve.complete:
                    print(json.dumps({"event": "entry_skipped", "mint": mint}))
                    del pending[mint]
                    continue
                positions = {
                    stake: buy_quantity(stake, reserve) for stake in args.stake_sol
                }
                for stake, quantity in positions.items():
                    ledger.execute(
                        "INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?, 'open')",
                        (
                            run_id,
                            mint,
                            stake,
                            now,
                            reserve.quote_reserve_sol,
                            reserve.token_reserve_raw,
                            quantity,
                        ),
                    )
                ledger.commit()
                state.update(
                    {
                        "phase": "open",
                        "entry_ms": now,
                        "entry_price": reserve.price,
                        "peak_price": reserve.price,
                        "trail_armed": False,
                        "positions": positions,
                    }
                )
                print(json.dumps({"event": "paper_buy", "mint": mint}))
                phase = "open"

            if phase == "open":
                reserve = latest_reserve(main, mint)
                if reserve is None:
                    continue
                state["peak_price"] = max(float(state["peak_price"]), reserve.price)
                change = reserve.price / float(state["entry_price"]) - 1.0
                if change >= 0.15:
                    state["trail_armed"] = True
                reason = None
                if change <= -0.08:
                    reason = "hard_stop"
                elif (
                    bool(state["trail_armed"])
                    and reserve.price / float(state["peak_price"]) - 1.0 <= -0.15
                ):
                    reason = "trailing_stop"
                elif reserve.complete:
                    reason = "curve_complete"
                elif now >= int(state["entry_ms"]) + 60_000:
                    reason = "timeout"
                if reason:
                    state["exit_reason"] = reason
                    state["exit_signal_ms"] = now
                    state["exit_due_ms"] = now + 1_000
                    state["phase"] = "await_exit"
                    phase = "await_exit"

            if phase == "await_exit" and now >= int(state["exit_due_ms"]):
                reserve = latest_reserve(main, mint)
                if reserve is None:
                    continue
                for stake, quantity in state["positions"].items():
                    proceeds = sell_value(float(quantity), reserve)
                    gross_return = proceeds / float(stake) - 1.0
                    modeled_cost = float(stake) * args.cost_rate
                    net_pnl = proceeds - float(stake) - modeled_cost
                    ledger.execute(
                        "INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            run_id,
                            mint,
                            stake,
                            int(state["entry_ms"]),
                            int(state["exit_signal_ms"]),
                            now,
                            str(state["exit_reason"]),
                            float(state["entry_price"]),
                            reserve.price,
                            gross_return,
                            modeled_cost,
                            net_pnl,
                        ),
                    )
                    ledger.execute(
                        "UPDATE positions SET status = 'closed' "
                        "WHERE run_id = ? AND mint = ? AND stake_sol = ?",
                        (run_id, mint, stake),
                    )
                ledger.commit()
                print(
                    json.dumps(
                        {
                            "event": "paper_sell",
                            "mint": mint,
                            "reason": state["exit_reason"],
                        }
                    )
                )
                del pending[mint]

        if wake_socket is None:
            time.sleep(max(0.001, args.poll_ms / 1000))
        else:
            with contextlib.suppress(TimeoutError):
                wake_socket.recvfrom(64)

    ledger.commit()
    ledger.close()
    main.close()
    watcher.close()
    if wake_socket is not None:
        wake_socket.close()
    print(json.dumps({"event": "stopped", "run_id": run_id}))


def report(path: Path) -> dict[str, object]:
    ledger = open_ledger(path)
    run = ledger.execute("SELECT * FROM runs ORDER BY started_at_ms DESC LIMIT 1").fetchone()
    if run is None:
        return {"error": "no runs"}
    run_id = str(run["run_id"])
    rows = ledger.execute(
        """
        SELECT stake_sol, COUNT(*) trades, SUM(net_pnl_sol) net_pnl_sol,
               AVG(net_pnl_sol / stake_sol) mean_return,
               MIN(net_pnl_sol / stake_sol) worst_return,
               MAX(net_pnl_sol / stake_sol) best_return
        FROM trades WHERE run_id = ? GROUP BY stake_sol ORDER BY stake_sol
        """,
        (run_id,),
    ).fetchall()
    candidates = ledger.execute(
        "SELECT accepted, reason, COUNT(*) n FROM candidates WHERE run_id = ? "
        "GROUP BY accepted, reason",
        (run_id,),
    ).fetchall()
    open_positions = ledger.execute(
        "SELECT COUNT(*) FROM positions WHERE run_id = ? AND status = 'open'",
        (run_id,),
    ).fetchone()[0]
    result = {
        "run_id": run_id,
        "started_at_ms": int(run["started_at_ms"]),
        "config": json.loads(str(run["config_json"])),
        "candidates": [dict(row) for row in candidates],
        "open_positions": int(open_positions),
        "sizes": [dict(row) for row in rows],
    }
    ledger.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Forward Strategy 1 multi-size paper engine")
    parser.add_argument("mode", choices=("live", "report"))
    parser.add_argument("--main-db", type=Path)
    parser.add_argument("--watcher-db", type=Path)
    parser.add_argument("--ledger-db", type=Path, required=True)
    parser.add_argument("--history-json", type=Path)
    parser.add_argument("--stake-sol", type=float, nargs="+", default=(0.10, 0.15, 0.20, 0.325))
    parser.add_argument("--wallet", default=DEFAULT_WALLET)
    parser.add_argument("--cost-rate", type=float, default=0.04)
    parser.add_argument("--sol-usd", type=float, default=77.97)
    parser.add_argument("--deployer-threshold-usd", type=float, default=15_000)
    parser.add_argument("--poll-ms", type=int, default=10)
    parser.add_argument("--wake-addr")
    args = parser.parse_args()
    if args.mode == "report":
        print(json.dumps(report(args.ledger_db), indent=2))
        return
    if args.main_db is None or args.watcher_db is None or args.history_json is None:
        parser.error("live mode requires --main-db, --watcher-db and --history-json")
    live(args)


if __name__ == "__main__":
    main()
