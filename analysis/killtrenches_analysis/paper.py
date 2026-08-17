from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import json
import signal
import socket
import sqlite3
import ssl
import statistics
import time
import urllib.request
import uuid
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from .db import collection_sessions, connect_read_only

DEFAULT_WALLET = "2CQgjcdNEo7WtbQLpJTAVcC3Ga61pNvRDTgP5grzctFG"


@dataclass(frozen=True)
class PaperConfig:
    target_wallet: str = DEFAULT_WALLET
    decision_seconds: float = 5.0
    activity_lookback_seconds: float = 1.0
    entry_latency_seconds: float = 1.0
    exit_latency_seconds: float = 1.0
    horizon_seconds: float = 30.0
    take_profit: float = 0.40
    stop_loss: float = 0.20
    stake_sol: float = 0.01
    initial_balance_sol: float = 1.0
    round_trip_cost_bps: float = 600.0
    fixed_round_trip_cost_sol: float = 0.0
    require_non_mayhem: bool = True
    min_create_buy_sol: float = 0.0
    max_creator_prior_launches: int | None = None
    min_first_second_volume_sol: float = 0.0
    min_first_second_wallets: int = 0
    min_target_remaining_fraction: float = 0.0

    @property
    def variable_cost_rate(self) -> float:
        return self.round_trip_cost_bps / 10_000.0


@dataclass(frozen=True)
class PricePoint:
    observed_at_ms: int
    price: float
    complete: bool = False


@dataclass(frozen=True)
class Candidate:
    mint: str
    launch_ms: int
    wallet_buy_ms: int
    creator: str
    launch_signature: str
    mayhem: bool
    create_buy_sol: float
    creator_prior_launches: int
    first_second_volume_sol: float
    first_second_wallets: int
    target_remaining_fraction: float
    activity_count: int


@dataclass(frozen=True)
class PaperTrade:
    mint: str
    launch_ms: int
    wallet_buy_ms: int
    signal_ms: int
    entry_ms: int
    exit_signal_ms: int
    exit_ms: int
    exit_reason: str
    stake_sol: float
    entry_price: float
    exit_price: float
    gross_return: float
    variable_cost_sol: float
    fixed_cost_sol: float
    net_pnl_sol: float
    balance_after_sol: float
    create_buy_sol: float
    creator_prior_launches: int
    first_second_volume_sol: float
    first_second_wallets: int
    activity_count: int


def reserve_price(quote_raw: object, token_raw: object) -> float:
    quote = int(str(quote_raw))
    token = int(str(token_raw))
    return quote / token if token > 0 else 0.0


def latest_point_at_or_before(points: list[PricePoint], at_ms: int) -> PricePoint | None:
    if not points:
        return None
    times = [point.observed_at_ms for point in points]
    index = bisect_right(times, at_ms) - 1
    return points[index] if index >= 0 else None


def evaluate_candidate(
    candidate: Candidate,
    points: list[PricePoint],
    config: PaperConfig,
    balance_before: float,
) -> PaperTrade | None:
    """Replay an executable market-order path with entry and exit latency.

    A stop is not clipped to its threshold: the fill uses the state visible when
    the delayed exit lands, preserving gap-through losses.
    """
    signal_ms = max(
        candidate.wallet_buy_ms,
        candidate.launch_ms + round(config.decision_seconds * 1000),
    )
    entry_due_ms = signal_ms + round(config.entry_latency_seconds * 1000)
    entry = latest_point_at_or_before(points, entry_due_ms)
    if entry is None or entry.price <= 0 or entry.complete:
        return None

    exit_signal_ms = entry_due_ms + round(config.horizon_seconds * 1000)
    exit_reason = "timeout"
    for point in points:
        if point.observed_at_ms <= entry_due_ms:
            continue
        if point.observed_at_ms > exit_signal_ms:
            break
        change = point.price / entry.price - 1.0
        if change >= config.take_profit:
            exit_signal_ms = point.observed_at_ms
            exit_reason = "take_profit"
            break
        if change <= -config.stop_loss:
            exit_signal_ms = point.observed_at_ms
            exit_reason = "stop_loss"
            break

    exit_due_ms = exit_signal_ms + round(config.exit_latency_seconds * 1000)
    exit_point = latest_point_at_or_before(points, exit_due_ms)
    if exit_point is None or exit_point.price <= 0:
        return None
    gross_return = exit_point.price / entry.price - 1.0
    variable_cost = config.stake_sol * config.variable_cost_rate
    net_pnl = (
        config.stake_sol * gross_return
        - variable_cost
        - config.fixed_round_trip_cost_sol
    )
    return PaperTrade(
        mint=candidate.mint,
        launch_ms=candidate.launch_ms,
        wallet_buy_ms=candidate.wallet_buy_ms,
        signal_ms=signal_ms,
        entry_ms=entry_due_ms,
        exit_signal_ms=exit_signal_ms,
        exit_ms=exit_due_ms,
        exit_reason=exit_reason,
        stake_sol=config.stake_sol,
        entry_price=entry.price,
        exit_price=exit_point.price,
        gross_return=gross_return,
        variable_cost_sol=variable_cost,
        fixed_cost_sol=config.fixed_round_trip_cost_sol,
        net_pnl_sol=net_pnl,
        balance_after_sol=balance_before + net_pnl,
        create_buy_sol=candidate.create_buy_sol,
        creator_prior_launches=candidate.creator_prior_launches,
        first_second_volume_sol=candidate.first_second_volume_sol,
        first_second_wallets=candidate.first_second_wallets,
        activity_count=candidate.activity_count,
    )


def candidate_passes(candidate: Candidate, config: PaperConfig) -> tuple[bool, str]:
    if config.require_non_mayhem and candidate.mayhem:
        return False, "mayhem"
    if candidate.create_buy_sol < config.min_create_buy_sol:
        return False, "create_buy"
    if (
        config.max_creator_prior_launches is not None
        and candidate.creator_prior_launches > config.max_creator_prior_launches
    ):
        return False, "creator_history"
    if candidate.first_second_volume_sol < config.min_first_second_volume_sol:
        return False, "first_second_volume"
    if candidate.first_second_wallets < config.min_first_second_wallets:
        return False, "first_second_wallets"
    if (
        config.min_target_remaining_fraction > 0
        and candidate.target_remaining_fraction <= config.min_target_remaining_fraction
    ):
        return False, "target_position_closed"
    if candidate.activity_count <= 0:
        return False, "inactive_at_decision"
    return True, "accepted"


def _wallet_first_buys(
    watcher: sqlite3.Connection,
    wallet: str,
    start_ms: int,
    end_ms: int,
) -> dict[str, int]:
    rows = watcher.execute(
        """
        SELECT p.mint, MIN(w.observed_at_ms) AS first_buy_ms
        FROM pnl_events p JOIN wallet_transactions w USING(signature, wallet)
        WHERE p.wallet = ? AND p.action = 'buy'
          AND w.observed_at_ms BETWEEN ? AND ?
        GROUP BY p.mint
        """,
        (wallet, start_ms, end_ms),
    )
    return {str(row["mint"]): int(row["first_buy_ms"]) for row in rows}


def _launch_rows(
    main: sqlite3.Connection,
    selected: set[str],
    end_ms: int,
) -> tuple[dict[str, sqlite3.Row], dict[str, int]]:
    launches: dict[str, sqlite3.Row] = {}
    prior_by_mint: dict[str, int] = {}
    creator_counts: Counter[str] = Counter()
    rows = main.execute(
        """
        SELECT l.*, r.observed_at_ms AS launch_ms
        FROM launches l CROSS JOIN raw_transactions r ON r.signature = l.signature
        WHERE r.observed_at_ms <= ?
        ORDER BY r.observed_at_ms, l.slot, COALESCE(l.transaction_index, 999999), l.log_index
        """,
        (end_ms,),
    )
    for row in rows:
        mint = str(row["mint"])
        prior_by_mint[mint] = creator_counts[str(row["creator"])]
        creator_counts[str(row["creator"])] += 1
        if mint in selected:
            launches[mint] = row
    return launches, prior_by_mint


def _load_market_data(
    main: sqlite3.Connection,
    launches: dict[str, sqlite3.Row],
    target_wallet: str,
    end_ms: int,
) -> tuple[
    dict[str, list[PricePoint]],
    dict[str, list[tuple[int, str, bool, int]]],
    dict[str, float],
]:
    points: dict[str, list[PricePoint]] = defaultdict(list)
    activity: dict[str, list[tuple[int, str, bool, int]]] = defaultdict(list)
    create_buy: dict[str, float] = defaultdict(float)
    for mint, launch in launches.items():
        initial = reserve_price(
            launch["virtual_quote_reserves"], launch["virtual_token_reserves"]
        )
        if initial > 0:
            points[mint].append(PricePoint(int(launch["launch_ms"]), initial))

    # These databases contain large compressed raw payloads. Querying all trades
    # and filtering selected mints in Python can make SQLite choose a raw-table
    # scan. Mint-targeted reads preserve the same rows while using the existing
    # trades_mint_time_idx and curve_snapshots_mint_time_idx indexes.
    for mint, launch in launches.items():
        for row in main.execute(
            """
            SELECT t.*, r.observed_at_ms
            FROM trades t CROSS JOIN raw_transactions r ON r.signature = t.signature
            WHERE t.mint = ? AND r.observed_at_ms <= ?
            ORDER BY r.observed_at_ms, t.slot,
                     COALESCE(t.transaction_index, 999999), t.log_index
            """,
            (mint, end_ms),
        ):
            price = reserve_price(
                row["virtual_quote_reserves"], row["virtual_token_reserves"]
            )
            if price > 0:
                points[mint].append(PricePoint(int(row["observed_at_ms"]), price))
            if str(row["user"]) != target_wallet:
                activity[mint].append(
                    (
                        int(row["observed_at_ms"]),
                        str(row["user"]),
                        bool(row["is_buy"]),
                        int(str(row["quote_amount"])),
                    )
                )
            if str(row["signature"]) == str(launch["signature"]) and bool(row["is_buy"]):
                create_buy[mint] += int(str(row["quote_amount"])) / 1_000_000_000

        for row in main.execute(
            """
            SELECT observed_at_ms, virtual_quote_reserves,
                   virtual_token_reserves, complete
            FROM curve_snapshots
            WHERE mint = ? AND observed_at_ms <= ?
              AND virtual_quote_reserves IS NOT NULL
            ORDER BY observed_at_ms, slot
            """,
            (mint, end_ms),
        ):
            price = reserve_price(
                row["virtual_quote_reserves"], row["virtual_token_reserves"]
            )
            if price > 0:
                points[mint].append(
                    PricePoint(int(row["observed_at_ms"]), price, bool(row["complete"]))
                )
    for mint in points:
        points[mint] = sorted(
            set(points[mint]), key=lambda point: (point.observed_at_ms, point.price)
        )
    return points, activity, create_buy


def build_candidates(
    main: sqlite3.Connection,
    watcher: sqlite3.Connection,
    config: PaperConfig,
    start_ms: int,
    end_ms: int,
) -> tuple[list[Candidate], dict[str, list[PricePoint]]]:
    first_buys = _wallet_first_buys(watcher, config.target_wallet, start_ms, end_ms)
    wallet_events: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for row in watcher.execute(
        """
        SELECT p.mint, w.observed_at_ms, p.token_delta_raw
        FROM pnl_events p JOIN wallet_transactions w USING(signature, wallet)
        WHERE p.wallet = ? AND w.observed_at_ms BETWEEN ? AND ?
        ORDER BY w.observed_at_ms, w.slot, COALESCE(w.transaction_index, 999999)
        """,
        (config.target_wallet, start_ms, end_ms),
    ):
        wallet_events[str(row["mint"])].append(
            (int(row["observed_at_ms"]), int(str(row["token_delta_raw"])))
        )
    launches, prior = _launch_rows(main, set(first_buys), end_ms)
    points, activity, create_buy = _load_market_data(
        main, launches, config.target_wallet, end_ms
    )
    candidates: list[Candidate] = []
    for mint, wallet_buy_ms in first_buys.items():
        launch = launches.get(mint)
        if launch is None or not (start_ms <= int(launch["launch_ms"]) <= end_ms):
            continue
        launch_ms = int(launch["launch_ms"])
        signal_ms = max(
            wallet_buy_ms, launch_ms + round(config.decision_seconds * 1000)
        )
        activity_start = signal_ms - round(config.activity_lookback_seconds * 1000)
        tape = activity.get(mint, [])
        recent = [event for event in tape if activity_start < event[0] <= signal_ms]
        first_second = [event for event in tape if launch_ms <= event[0] <= launch_ms + 1000]
        position_events = wallet_events.get(mint, [])
        initial_quantity = next(
            (delta for _observed, delta in position_events if delta > 0), 0
        )
        remaining_quantity = sum(
            delta for observed, delta in position_events if observed <= signal_ms
        )
        remaining_fraction = (
            remaining_quantity / initial_quantity if initial_quantity > 0 else 0.0
        )
        candidates.append(
            Candidate(
                mint=mint,
                launch_ms=launch_ms,
                wallet_buy_ms=wallet_buy_ms,
                creator=str(launch["creator"]),
                launch_signature=str(launch["signature"]),
                mayhem=bool(launch["is_mayhem_mode"]),
                create_buy_sol=create_buy.get(mint, 0.0),
                creator_prior_launches=prior.get(mint, 0),
                first_second_volume_sol=sum(event[3] for event in first_second)
                / 1_000_000_000,
                first_second_wallets=len({event[1] for event in first_second}),
                target_remaining_fraction=remaining_fraction,
                activity_count=len(recent),
            )
        )
    candidates.sort(key=lambda candidate: (candidate.launch_ms, candidate.mint))
    return candidates, points


SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_runs (
    run_id       TEXT PRIMARY KEY,
    mode         TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL,
    main_db      TEXT NOT NULL,
    watcher_db   TEXT NOT NULL,
    config_json  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_candidates (
    run_id       TEXT NOT NULL,
    mint         TEXT NOT NULL,
    launch_ms    INTEGER NOT NULL,
    wallet_buy_ms INTEGER NOT NULL,
    accepted     INTEGER NOT NULL,
    reason       TEXT NOT NULL,
    features_json TEXT NOT NULL,
    PRIMARY KEY (run_id, mint)
);

CREATE TABLE IF NOT EXISTS paper_trades (
    run_id       TEXT NOT NULL,
    mint         TEXT NOT NULL,
    launch_ms    INTEGER NOT NULL,
    wallet_buy_ms INTEGER NOT NULL,
    signal_ms    INTEGER NOT NULL,
    entry_ms     INTEGER NOT NULL,
    exit_signal_ms INTEGER NOT NULL,
    exit_ms      INTEGER NOT NULL,
    exit_reason  TEXT NOT NULL,
    stake_sol    REAL NOT NULL,
    entry_price  REAL NOT NULL,
    exit_price   REAL NOT NULL,
    gross_return REAL NOT NULL,
    variable_cost_sol REAL NOT NULL,
    fixed_cost_sol REAL NOT NULL,
    net_pnl_sol  REAL NOT NULL,
    balance_after_sol REAL NOT NULL,
    features_json TEXT NOT NULL,
    PRIMARY KEY (run_id, mint)
);

CREATE TABLE IF NOT EXISTS paper_confirmations (
    run_id          TEXT NOT NULL,
    mint            TEXT NOT NULL,
    signal_signature TEXT NOT NULL,
    checked_at_ms   INTEGER NOT NULL,
    status          TEXT NOT NULL,
    chain_error_json TEXT,
    PRIMARY KEY (run_id, mint)
);
"""


def open_ledger(path: Path) -> sqlite3.Connection:
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.executescript(SCHEMA)
    return connection


def record_run(
    ledger: sqlite3.Connection,
    run_id: str,
    mode: str,
    main_db: Path,
    watcher_db: Path,
    config: PaperConfig,
) -> None:
    ledger.execute(
        "INSERT INTO paper_runs VALUES (?, ?, ?, ?, ?, ?)",
        (
            run_id,
            mode,
            int(time.time() * 1000),
            str(main_db.expanduser().resolve()),
            str(watcher_db.expanduser().resolve()),
            json.dumps(asdict(config), sort_keys=True),
        ),
    )
    ledger.commit()


def replay(
    main_db: Path,
    watcher_db: Path,
    ledger_db: Path,
    config: PaperConfig,
    start_ms: int | None,
    end_ms: int | None,
) -> dict[str, object]:
    main = connect_read_only(main_db)
    watcher = connect_read_only(watcher_db)
    if start_ms is None or end_ms is None:
        sessions = collection_sessions(main)
        if not sessions:
            raise ValueError("collector database has no observable sessions")
        session_start, session_end = sessions[-1]
        start_ms = start_ms if start_ms is not None else session_start
        end_ms = end_ms if end_ms is not None else session_end

    candidates, points = build_candidates(main, watcher, config, start_ms, end_ms)
    main.close()
    watcher.close()
    ledger = open_ledger(ledger_db)
    run_id = f"replay-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    record_run(ledger, run_id, "replay", main_db, watcher_db, config)
    balance = config.initial_balance_sol
    rejection_reasons: Counter[str] = Counter()
    trades: list[PaperTrade] = []
    for candidate in candidates:
        accepted, reason = candidate_passes(candidate, config)
        ledger.execute(
            "INSERT INTO paper_candidates VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                candidate.mint,
                candidate.launch_ms,
                candidate.wallet_buy_ms,
                int(accepted),
                reason,
                json.dumps(asdict(candidate), sort_keys=True),
            ),
        )
        if not accepted:
            rejection_reasons[reason] += 1
            continue
        signal_ms = max(
            candidate.wallet_buy_ms,
            candidate.launch_ms + round(config.decision_seconds * 1000),
        )
        required_until_ms = signal_ms + round(
            (
                config.entry_latency_seconds
                + config.horizon_seconds
                + config.exit_latency_seconds
            )
            * 1000
        )
        if required_until_ms > end_ms:
            rejection_reasons["right_censored"] += 1
            continue
        if balance < config.stake_sol + config.fixed_round_trip_cost_sol:
            rejection_reasons["insufficient_balance"] += 1
            continue
        trade = evaluate_candidate(candidate, points.get(candidate.mint, []), config, balance)
        if trade is None:
            rejection_reasons["unpriced"] += 1
            continue
        balance = trade.balance_after_sol
        trades.append(trade)
        ledger.execute(
            "INSERT INTO paper_trades VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                trade.mint,
                trade.launch_ms,
                trade.wallet_buy_ms,
                trade.signal_ms,
                trade.entry_ms,
                trade.exit_signal_ms,
                trade.exit_ms,
                trade.exit_reason,
                trade.stake_sol,
                trade.entry_price,
                trade.exit_price,
                trade.gross_return,
                trade.variable_cost_sol,
                trade.fixed_cost_sol,
                trade.net_pnl_sol,
                trade.balance_after_sol,
                json.dumps(
                    {
                        "create_buy_sol": trade.create_buy_sol,
                        "creator_prior_launches": trade.creator_prior_launches,
                        "first_second_volume_sol": trade.first_second_volume_sol,
                        "first_second_wallets": trade.first_second_wallets,
                        "target_remaining_fraction": candidate.target_remaining_fraction,
                        "activity_count": trade.activity_count,
                    },
                    sort_keys=True,
                ),
            ),
        )
    ledger.commit()
    ledger.close()
    net_returns = [trade.net_pnl_sol / trade.stake_sol for trade in trades]
    summary = {
        "run_id": run_id,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "candidates": len(candidates),
        "trades": len(trades),
        "wins": sum(trade.net_pnl_sol > 0 for trade in trades),
        "win_rate": (
            sum(trade.net_pnl_sol > 0 for trade in trades) / len(trades) if trades else 0.0
        ),
        "net_pnl_sol": sum(trade.net_pnl_sol for trade in trades),
        "return_on_deployed": (
            sum(trade.net_pnl_sol for trade in trades)
            / (len(trades) * config.stake_sol)
            if trades
            else 0.0
        ),
        "median_net_return": statistics.median(net_returns) if net_returns else 0.0,
        "ending_balance_sol": balance,
        "exit_reasons": dict(Counter(trade.exit_reason for trade in trades)),
        "rejections": dict(rejection_reasons),
        "ledger": str(ledger_db.expanduser().resolve()),
        "config": asdict(config),
    }
    return summary


def _latest_curve_point(main: sqlite3.Connection, mint: str) -> PricePoint | None:
    snapshot = main.execute(
        """
        SELECT observed_at_ms, virtual_quote_reserves, virtual_token_reserves, complete
        FROM curve_snapshots
        WHERE mint = ? AND virtual_quote_reserves IS NOT NULL
        ORDER BY observed_at_ms DESC, slot DESC LIMIT 1
        """,
        (mint,),
    ).fetchone()
    trade = main.execute(
        """
        SELECT r.observed_at_ms, t.virtual_quote_reserves, t.virtual_token_reserves
        FROM trades t JOIN raw_transactions r USING(signature)
        WHERE t.mint = ? ORDER BY r.observed_at_ms DESC, t.slot DESC LIMIT 1
        """,
        (mint,),
    ).fetchone()
    choices: list[PricePoint] = []
    if snapshot is not None:
        price = reserve_price(
            snapshot["virtual_quote_reserves"], snapshot["virtual_token_reserves"]
        )
        if price > 0:
            choices.append(
                PricePoint(int(snapshot["observed_at_ms"]), price, bool(snapshot["complete"]))
            )
    if trade is not None:
        price = reserve_price(trade["virtual_quote_reserves"], trade["virtual_token_reserves"])
        if price > 0:
            choices.append(PricePoint(int(trade["observed_at_ms"]), price))
    return max(choices, key=lambda point: point.observed_at_ms) if choices else None


def _default_rpc_url() -> str | None:
    env_path = Path(".env")
    if not env_path.exists():
        return None
    for line in env_path.read_text().splitlines():
        if not line.startswith("SOLANA_WSS_URL="):
            continue
        value = line.split("=", 1)[1].strip().strip('"').strip("'")
        if value.startswith("wss://"):
            return "https://" + value.removeprefix("wss://")
        if value.startswith("ws://"):
            return "http://" + value.removeprefix("ws://")
    return None


def _confirmation_status(rpc_url: str, signature: str) -> tuple[str, str | None]:
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getSignatureStatuses",
            "params": [[signature], {"searchTransactionHistory": True}],
        }
    ).encode()
    request = urllib.request.Request(
        rpc_url, body, {"Content-Type": "application/json"}, method="POST"
    )
    ssl_context = ssl.create_default_context(
        cafile="/etc/ssl/cert.pem" if Path("/etc/ssl/cert.pem").exists() else None
    )
    with urllib.request.urlopen(request, timeout=3, context=ssl_context) as response:
        result = json.loads(response.read())
    if result.get("error"):
        return "rpc_error", json.dumps(result["error"], sort_keys=True)
    value = result.get("result", {}).get("value", [None])[0]
    if value is None:
        return "not_found", None
    chain_error = value.get("err")
    return str(value.get("confirmationStatus") or "unknown"), (
        json.dumps(chain_error, sort_keys=True) if chain_error is not None else None
    )


def live(
    main_db: Path,
    watcher_db: Path,
    ledger_db: Path,
    config: PaperConfig,
    poll_ms: int,
    wake_addr: str | None,
    rpc_url: str | None,
) -> None:
    """Run a forward-only paper account.

    The live loop intentionally starts at invocation time and never backfills trades.
    It uses the same decision rules as replay, but actual polling delay is added to
    configured latency rather than erased.
    """
    main = connect_read_only(main_db)
    watcher = connect_read_only(watcher_db)
    ledger = open_ledger(ledger_db)
    run_id = f"live-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    record_run(ledger, run_id, "live", main_db, watcher_db, config)
    started_ms = int(time.time() * 1000)
    cursor_ms = started_ms
    balance = config.initial_balance_sol
    pending: dict[str, dict[str, object]] = {}
    confirmation_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
    confirmation_futures: dict[
        concurrent.futures.Future[tuple[str, str | None]], tuple[str, str]
    ] = {}
    stopping = False
    wake_socket: socket.socket | None = None
    if wake_addr:
        host, separator, port_text = wake_addr.rpartition(":")
        if not separator or not host or not port_text:
            raise ValueError("wake address must look like 127.0.0.1:9471")
        wake_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        wake_socket.bind((host, int(port_text)))
        wake_socket.settimeout(max(0.01, poll_ms / 1000))

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    print(json.dumps({"run_id": run_id, "started_at_ms": started_ms, "mode": "live"}))
    while not stopping:
        now = int(time.time() * 1000)
        rows = watcher.execute(
            """
            SELECT p.mint, w.signature, w.observed_at_ms AS buy_ms
            FROM pnl_events p JOIN wallet_transactions w USING(signature, wallet)
            WHERE p.wallet = ? AND p.action = 'buy'
              AND w.observed_at_ms > ? AND w.observed_at_ms <= ?
            ORDER BY w.observed_at_ms, w.slot, COALESCE(w.transaction_index, 999999)
            """,
            (config.target_wallet, cursor_ms, now),
        ).fetchall()
        cursor_ms = now
        for row in rows:
            pending.setdefault(
                str(row["mint"]),
                {
                    "state": "await_launch",
                    "wallet_buy_ms": int(row["buy_ms"]),
                    "wallet_signature": str(row["signature"]),
                },
            )

        for future, (mint, signature) in list(confirmation_futures.items()):
            if not future.done():
                continue
            try:
                status, chain_error = future.result()
            except Exception as error:  # network audit failure must never stop paper trading
                status, chain_error = "rpc_error", json.dumps(str(error))
            ledger.execute(
                "INSERT OR REPLACE INTO paper_confirmations VALUES (?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    mint,
                    signature,
                    int(time.time() * 1000),
                    status,
                    chain_error,
                ),
            )
            ledger.commit()
            del confirmation_futures[future]

        for mint, state in list(pending.items()):
            phase = str(state["state"])
            if phase == "await_launch":
                launch = main.execute(
                    """
                    SELECT l.*, r.observed_at_ms AS launch_ms
                    FROM launches l JOIN raw_transactions r USING(signature)
                    WHERE l.mint = ?
                    """,
                    (mint,),
                ).fetchone()
                if launch is None:
                    continue
                state["launch"] = dict(launch)
                state["signal_due_ms"] = max(
                    int(state["wallet_buy_ms"]),
                    int(launch["launch_ms"]) + round(config.decision_seconds * 1000),
                )
                state["state"] = "await_signal"
                phase = "await_signal"

            if phase == "await_signal" and now >= int(state["signal_due_ms"]):
                launch = state["launch"]
                signal_ms = int(state["signal_due_ms"])
                activity_start = signal_ms - round(config.activity_lookback_seconds * 1000)
                recent = main.execute(
                    """
                    SELECT COUNT(*) AS n
                    FROM trades t JOIN raw_transactions r USING(signature)
                    WHERE t.mint = ? AND t.user != ?
                      AND r.observed_at_ms > ? AND r.observed_at_ms <= ?
                    """,
                    (mint, config.target_wallet, activity_start, signal_ms),
                ).fetchone()
                first_second = main.execute(
                    """
                    SELECT COALESCE(SUM(CAST(t.quote_amount AS REAL)), 0) / 1e9 AS volume,
                           COUNT(DISTINCT t.user) AS wallets
                    FROM trades t JOIN raw_transactions r USING(signature)
                    WHERE t.mint = ? AND t.user != ?
                      AND r.observed_at_ms BETWEEN ? AND ?
                    """,
                    (
                        mint,
                        config.target_wallet,
                        int(launch["launch_ms"]),
                        int(launch["launch_ms"]) + 1000,
                    ),
                ).fetchone()
                create_buy = main.execute(
                    """
                    SELECT COALESCE(SUM(CASE WHEN is_buy = 1
                               THEN CAST(quote_amount AS REAL) ELSE 0 END), 0) / 1e9
                    FROM trades WHERE signature = ?
                    """,
                    (str(launch["signature"]),),
                ).fetchone()[0]
                creator_prior = main.execute(
                    """
                    SELECT COUNT(*) FROM launches l JOIN raw_transactions r USING(signature)
                    WHERE l.creator = ? AND r.observed_at_ms < ?
                    """,
                    (str(launch["creator"]), int(launch["launch_ms"])),
                ).fetchone()[0]
                position_rows = watcher.execute(
                    """
                    SELECT p.token_delta_raw
                    FROM pnl_events p JOIN wallet_transactions w USING(signature, wallet)
                    WHERE p.wallet = ? AND p.mint = ? AND w.observed_at_ms <= ?
                    ORDER BY w.observed_at_ms, w.slot,
                             COALESCE(w.transaction_index, 999999)
                    """,
                    (config.target_wallet, mint, signal_ms),
                ).fetchall()
                position_deltas = [int(str(row[0])) for row in position_rows]
                initial_quantity = next((delta for delta in position_deltas if delta > 0), 0)
                remaining_fraction = (
                    sum(position_deltas) / initial_quantity if initial_quantity > 0 else 0.0
                )
                candidate = Candidate(
                    mint=mint,
                    launch_ms=int(launch["launch_ms"]),
                    wallet_buy_ms=int(state["wallet_buy_ms"]),
                    creator=str(launch["creator"]),
                    launch_signature=str(launch["signature"]),
                    mayhem=bool(launch["is_mayhem_mode"]),
                    create_buy_sol=float(create_buy),
                    creator_prior_launches=int(creator_prior),
                    first_second_volume_sol=float(first_second["volume"]),
                    first_second_wallets=int(first_second["wallets"]),
                    target_remaining_fraction=remaining_fraction,
                    activity_count=int(recent["n"]),
                )
                accepted, reason = candidate_passes(candidate, config)
                ledger.execute(
                    "INSERT INTO paper_candidates VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        mint,
                        candidate.launch_ms,
                        candidate.wallet_buy_ms,
                        int(accepted),
                        reason,
                        json.dumps(asdict(candidate), sort_keys=True),
                    ),
                )
                ledger.commit()
                if not accepted:
                    print(json.dumps({"mint": mint, "event": "rejected", "reason": reason}))
                    del pending[mint]
                    continue
                state["candidate"] = candidate
                if rpc_url is not None:
                    signature = str(state["wallet_signature"])
                    future = confirmation_pool.submit(
                        _confirmation_status, rpc_url, signature
                    )
                    confirmation_futures[future] = (mint, signature)
                state["entry_due_ms"] = now + round(config.entry_latency_seconds * 1000)
                state["state"] = "await_entry"
                phase = "await_entry"

            if phase == "await_entry" and now >= int(state["entry_due_ms"]):
                point = _latest_curve_point(main, mint)
                if point is None or point.complete or balance < config.stake_sol:
                    print(json.dumps({"mint": mint, "event": "entry_skipped"}))
                    del pending[mint]
                    continue
                balance -= config.stake_sol
                state.update(
                    {
                        "state": "open",
                        "entry_ms": now,
                        "entry_price": point.price,
                        "exit_signal_ms": None,
                        "exit_reason": None,
                    }
                )
                print(json.dumps({"mint": mint, "event": "paper_buy", "balance": balance}))
                phase = "open"

            if phase == "open":
                point = _latest_curve_point(main, mint)
                if point is None:
                    continue
                change = point.price / float(state["entry_price"]) - 1.0
                reason = None
                if change >= config.take_profit:
                    reason = "take_profit"
                elif change <= -config.stop_loss:
                    reason = "stop_loss"
                elif now >= int(state["entry_ms"]) + round(config.horizon_seconds * 1000):
                    reason = "timeout"
                if reason:
                    state["exit_reason"] = reason
                    state["exit_signal_ms"] = now
                    state["exit_due_ms"] = now + round(config.exit_latency_seconds * 1000)
                    state["state"] = "await_exit"
                    phase = "await_exit"

            if phase == "await_exit" and now >= int(state["exit_due_ms"]):
                point = _latest_curve_point(main, mint)
                if point is None:
                    continue
                gross = point.price / float(state["entry_price"]) - 1.0
                variable = config.stake_sol * config.variable_cost_rate
                net = config.stake_sol * gross - variable - config.fixed_round_trip_cost_sol
                balance += config.stake_sol + net
                candidate = state["candidate"]
                trade = PaperTrade(
                    mint=mint,
                    launch_ms=candidate.launch_ms,
                    wallet_buy_ms=candidate.wallet_buy_ms,
                    signal_ms=int(state["signal_due_ms"]),
                    entry_ms=int(state["entry_ms"]),
                    exit_signal_ms=int(state["exit_signal_ms"]),
                    exit_ms=now,
                    exit_reason=str(state["exit_reason"]),
                    stake_sol=config.stake_sol,
                    entry_price=float(state["entry_price"]),
                    exit_price=point.price,
                    gross_return=gross,
                    variable_cost_sol=variable,
                    fixed_cost_sol=config.fixed_round_trip_cost_sol,
                    net_pnl_sol=net,
                    balance_after_sol=balance,
                    create_buy_sol=candidate.create_buy_sol,
                    creator_prior_launches=candidate.creator_prior_launches,
                    first_second_volume_sol=candidate.first_second_volume_sol,
                    first_second_wallets=candidate.first_second_wallets,
                    activity_count=candidate.activity_count,
                )
                values = asdict(trade)
                ledger.execute(
                    "INSERT INTO paper_trades VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        trade.mint,
                        trade.launch_ms,
                        trade.wallet_buy_ms,
                        trade.signal_ms,
                        trade.entry_ms,
                        trade.exit_signal_ms,
                        trade.exit_ms,
                        trade.exit_reason,
                        trade.stake_sol,
                        trade.entry_price,
                        trade.exit_price,
                        trade.gross_return,
                        trade.variable_cost_sol,
                        trade.fixed_cost_sol,
                        trade.net_pnl_sol,
                        trade.balance_after_sol,
                        json.dumps(values, sort_keys=True),
                    ),
                )
                ledger.commit()
                print(
                    json.dumps(
                        {
                            "mint": mint,
                            "event": "paper_sell",
                            "reason": trade.exit_reason,
                            "net_pnl_sol": trade.net_pnl_sol,
                            "balance": balance,
                        }
                    )
                )
                del pending[mint]
        if wake_socket is None:
            time.sleep(max(0.001, poll_ms / 1000))
        else:
            with contextlib.suppress(TimeoutError):
                wake_socket.recvfrom(64)
    ledger.commit()
    confirmation_pool.shutdown(wait=False, cancel_futures=True)
    ledger.close()
    main.close()
    watcher.close()
    if wake_socket is not None:
        wake_socket.close()
    print(json.dumps({"run_id": run_id, "event": "stopped", "balance": balance}))


def report(ledger_db: Path, run_id: str | None) -> dict[str, object]:
    ledger = sqlite3.connect(ledger_db.expanduser().resolve())
    ledger.row_factory = sqlite3.Row
    ledger.executescript(SCHEMA)
    if run_id is None:
        row = ledger.execute(
            "SELECT run_id FROM paper_runs ORDER BY created_at_ms DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise ValueError("paper ledger contains no runs")
        run_id = str(row["run_id"])
    run = ledger.execute(
        "SELECT * FROM paper_runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if run is None:
        raise ValueError(f"unknown paper run: {run_id}")
    config = json.loads(str(run["config_json"]))
    candidate_rows = ledger.execute(
        "SELECT accepted, reason, COUNT(*) AS n FROM paper_candidates "
        "WHERE run_id = ? GROUP BY accepted, reason",
        (run_id,),
    ).fetchall()
    trade_rows = ledger.execute(
        "SELECT * FROM paper_trades WHERE run_id = ? ORDER BY exit_ms", (run_id,)
    ).fetchall()
    confirmation_rows = ledger.execute(
        "SELECT status, COUNT(*) AS n FROM paper_confirmations "
        "WHERE run_id = ? GROUP BY status",
        (run_id,),
    ).fetchall()
    ledger.close()
    net_pnl = sum(float(row["net_pnl_sol"]) for row in trade_rows)
    stake = sum(float(row["stake_sol"]) for row in trade_rows)
    initial_balance = float(config["initial_balance_sol"])
    return {
        "run_id": run_id,
        "mode": str(run["mode"]),
        "created_at_ms": int(run["created_at_ms"]),
        "candidates": sum(int(row["n"]) for row in candidate_rows),
        "accepted_candidates": sum(
            int(row["n"]) for row in candidate_rows if bool(row["accepted"])
        ),
        "candidate_reasons": {
            str(row["reason"]): int(row["n"]) for row in candidate_rows
        },
        "trades": len(trade_rows),
        "wins": sum(float(row["net_pnl_sol"]) > 0 for row in trade_rows),
        "net_pnl_sol": net_pnl,
        "return_on_deployed": net_pnl / stake if stake else 0.0,
        "ending_balance_sol": (
            float(trade_rows[-1]["balance_after_sol"])
            if trade_rows
            else initial_balance
        ),
        "exit_reasons": dict(Counter(str(row["exit_reason"]) for row in trade_rows)),
        "confirmation_statuses": {
            str(row["status"]): int(row["n"]) for row in confirmation_rows
        },
        "config": config,
    }


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--main-db", type=Path, default=Path("data/kill_trenches.sqlite"))
    parser.add_argument("--watcher-db", type=Path, default=Path("data/watcher.sqlite"))
    parser.add_argument("--ledger-db", type=Path, default=Path("data/paper.sqlite"))
    parser.add_argument("--target-wallet", default=DEFAULT_WALLET)
    parser.add_argument("--decision-seconds", type=float, default=5.0)
    parser.add_argument("--activity-lookback-seconds", type=float, default=1.0)
    parser.add_argument("--entry-latency-seconds", type=float, default=1.0)
    parser.add_argument("--exit-latency-seconds", type=float, default=1.0)
    parser.add_argument("--horizon-seconds", type=float, default=30.0)
    parser.add_argument("--take-profit", type=float, default=0.40)
    parser.add_argument("--stop-loss", type=float, default=0.20)
    parser.add_argument("--stake-sol", type=float, default=0.01)
    parser.add_argument("--initial-balance-sol", type=float, default=1.0)
    parser.add_argument("--round-trip-cost-bps", type=float, default=600.0)
    parser.add_argument("--fixed-round-trip-cost-sol", type=float, default=0.0)
    parser.add_argument("--allow-mayhem", action="store_true")
    parser.add_argument("--min-create-buy-sol", type=float, default=0.0)
    parser.add_argument("--max-creator-prior-launches", type=int)
    parser.add_argument("--min-first-second-volume-sol", type=float, default=0.0)
    parser.add_argument("--min-first-second-wallets", type=int, default=0)
    parser.add_argument("--min-target-remaining-fraction", type=float, default=0.0)


def _config_from_args(args: argparse.Namespace) -> PaperConfig:
    return PaperConfig(
        target_wallet=args.target_wallet,
        decision_seconds=args.decision_seconds,
        activity_lookback_seconds=args.activity_lookback_seconds,
        entry_latency_seconds=args.entry_latency_seconds,
        exit_latency_seconds=args.exit_latency_seconds,
        horizon_seconds=args.horizon_seconds,
        take_profit=args.take_profit,
        stop_loss=args.stop_loss,
        stake_sol=args.stake_sol,
        initial_balance_sol=args.initial_balance_sol,
        round_trip_cost_bps=args.round_trip_cost_bps,
        fixed_round_trip_cost_sol=args.fixed_round_trip_cost_sol,
        require_non_mayhem=not args.allow_mayhem,
        min_create_buy_sol=args.min_create_buy_sol,
        max_creator_prior_launches=args.max_creator_prior_launches,
        min_first_second_volume_sol=args.min_first_second_volume_sol,
        min_first_second_wallets=args.min_first_second_wallets,
        min_target_remaining_fraction=args.min_target_remaining_fraction,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Latency-aware Strategy 1 paper account")
    subparsers = parser.add_subparsers(dest="command", required=True)
    replay_parser = subparsers.add_parser("replay", help="Replay captured databases")
    _add_common_arguments(replay_parser)
    replay_parser.add_argument("--start-ms", type=int)
    replay_parser.add_argument("--end-ms", type=int)
    live_parser = subparsers.add_parser("live", help="Forward-only live paper account")
    _add_common_arguments(live_parser)
    live_parser.add_argument("--poll-ms", type=int, default=10)
    live_parser.add_argument(
        "--wake-addr",
        help="loopback UDP address used by collectors to wake this process after a commit",
    )
    live_parser.add_argument(
        "--rpc-url",
        help="HTTP RPC URL for asynchronous confirmation audit; defaults to SOLANA_WSS_URL in .env",
    )
    report_parser = subparsers.add_parser("report", help="Summarize a paper ledger")
    report_parser.add_argument("--ledger-db", type=Path, default=Path("data/paper.sqlite"))
    report_parser.add_argument("--run-id")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.command == "report":
        print(json.dumps(report(args.ledger_db, args.run_id), indent=2, sort_keys=True))
        return
    config = _config_from_args(args)
    if args.command == "replay":
        result = replay(
            args.main_db,
            args.watcher_db,
            args.ledger_db,
            config,
            args.start_ms,
            args.end_ms,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        live(
            args.main_db,
            args.watcher_db,
            args.ledger_db,
            config,
            args.poll_ms,
            args.wake_addr,
            args.rpc_url or _default_rpc_url(),
        )


if __name__ == "__main__":
    main()
