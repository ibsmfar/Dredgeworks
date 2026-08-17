from __future__ import annotations

import math
import sqlite3
import statistics
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from urllib.parse import urlparse

from .db import collection_sessions, session_end_for

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

FEATURE_COLUMNS = [
    "is_mayhem_mode",
    "is_cashback_enabled",
    "quote_is_usdc",
    "launcher_generic",
    "launcher_rapidlaunch",
    "launcher_launchblitz",
    "launcher_uxento",
    "launcher_j7",
    "log_initial_virtual_quote",
    "log_initial_real_tokens",
    "trade_count",
    "buy_count",
    "sell_count",
    "buy_ratio",
    "unique_wallets",
    "unique_buyers",
    "unique_sellers",
    "round_trip_wallets",
    "quote_volume",
    "buy_quote_volume",
    "sell_quote_volume",
    "net_quote_flow",
    "volume_per_second",
    "top1_buy_share",
    "top3_buy_share",
    "buy_wallet_hhi",
    "creator_trade_count",
    "creator_quote_volume",
    "max_trades_same_slot",
    "slot_hhi",
    "first_trade_delay_seconds",
    "median_intertrade_ms",
    "price_final_multiple",
    "price_peak_multiple",
    "price_max_drawdown",
    "price_realized_volatility",
    "curve_update_count",
    "repeat_wallet_share",
    "max_prior_wallet_launches",
    "mean_prior_wallet_launches",
]


@dataclass(frozen=True)
class ExtractionResult:
    features: list[dict[str, object]]
    outcomes: list[dict[str, object]]
    wallet_edges: list[dict[str, object]]


def _float_ratio(numerator: int | float, denominator: int | float) -> float:
    return float(numerator) / float(denominator) if denominator else 0.0


def _quote_units(amount: str | int, quote_mint: str) -> float:
    decimals = 6 if quote_mint == USDC_MINT else 9
    return int(amount) / 10**decimals


def _price(quote_reserves: str | int, token_reserves: str | int) -> float:
    token = int(token_reserves)
    return int(quote_reserves) / token if token else 0.0


def _hhi(values: Iterable[float]) -> float:
    values = list(values)
    total = sum(values)
    return sum((value / total) ** 2 for value in values) if total else 0.0


def launcher_flags(uri: str) -> dict[str, float]:
    lowered = uri.lower()
    host = urlparse(lowered).netloc
    return {
        "launcher_generic": float(
            any(value in host for value in ("ipfs.io", "irys.xyz", "googleapis.com"))
        ),
        "launcher_rapidlaunch": float("rapid" in lowered),
        "launcher_launchblitz": float("launchblitz" in lowered),
        "launcher_uxento": float("uxento" in lowered),
        "launcher_j7": float("j7" in lowered),
    }


def _trajectory_metrics(prices: list[float], initial_price: float) -> dict[str, float]:
    usable = [price for price in prices if price > 0]
    if not usable or initial_price <= 0:
        return {
            "price_final_multiple": 1.0,
            "price_peak_multiple": 1.0,
            "price_max_drawdown": 0.0,
            "price_realized_volatility": 0.0,
        }
    sequence = [initial_price, *usable]
    peak = sequence[0]
    max_drawdown = 0.0
    log_returns: list[float] = []
    for previous, current in pairwise(sequence):
        peak = max(peak, current)
        max_drawdown = max(max_drawdown, 1.0 - current / peak)
        if previous > 0 and current > 0:
            log_returns.append(math.log(current / previous))
    volatility = statistics.pstdev(log_returns) if len(log_returns) > 1 else 0.0
    return {
        "price_final_multiple": sequence[-1] / initial_price,
        "price_peak_multiple": max(sequence) / initial_price,
        "price_max_drawdown": max_drawdown,
        "price_realized_volatility": volatility,
    }


def _load_grouped(connection: sqlite3.Connection, table: str) -> dict[str, list[sqlite3.Row]]:
    if table == "curve_snapshots":
        query = "SELECT * FROM curve_snapshots ORDER BY mint, observed_at_ms, slot"
    elif table == "trades":
        query = (
            "SELECT t.*, r.observed_at_ms FROM trades t "
            "JOIN raw_transactions r USING (signature) "
            "ORDER BY t.mint, r.observed_at_ms, t.slot, t.log_index"
        )
    else:
        raise ValueError(f"unsupported grouped table: {table}")
    rows = connection.execute(query)
    grouped: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        grouped[str(row["mint"])].append(row)
    return grouped


def extract_dataset(
    connection: sqlite3.Connection,
    decision_window_seconds: int = 15,
    outcome_window_seconds: int = 600,
) -> ExtractionResult:
    if decision_window_seconds <= 0:
        raise ValueError("decision window must be positive")
    if outcome_window_seconds < decision_window_seconds:
        raise ValueError("outcome window must not precede the decision window")

    launches = connection.execute(
        """
        SELECT l.*, r.observed_at_ms AS launch_observed_at_ms
        FROM launches l JOIN raw_transactions r USING (signature)
        ORDER BY l.event_timestamp, l.slot, l.transaction_index, l.log_index
        """
    ).fetchall()
    trades_by_mint = _load_grouped(connection, "trades")
    snapshots_by_mint = _load_grouped(connection, "curve_snapshots")
    sessions = collection_sessions(connection)

    wallet_prior_launches: dict[str, int] = defaultdict(int)
    edge_stats: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"shared_launches": 0, "same_transaction": 0, "creator_link": 0}
    )
    features: list[dict[str, object]] = []
    outcomes: list[dict[str, object]] = []

    for launch in launches:
        mint = str(launch["mint"])
        launch_time = int(launch["event_timestamp"])
        launch_observed = int(launch["launch_observed_at_ms"])
        trades = trades_by_mint.get(mint, [])
        decision_trades = [
            trade
            for trade in trades
            if 0 <= int(trade["observed_at_ms"]) - launch_observed <= decision_window_seconds * 1000
        ]
        outcome_trades = [
            trade
            for trade in trades
            if 0 <= int(trade["observed_at_ms"]) - launch_observed <= outcome_window_seconds * 1000
        ]
        snapshots = snapshots_by_mint.get(mint, [])
        decision_snapshots = [
            snapshot
            for snapshot in snapshots
            if 0
            <= int(snapshot["observed_at_ms"]) - launch_observed
            <= decision_window_seconds * 1000
        ]
        outcome_snapshots = [
            snapshot
            for snapshot in snapshots
            if 0
            <= int(snapshot["observed_at_ms"]) - launch_observed
            <= outcome_window_seconds * 1000
        ]

        record, participants = _launch_features(
            launch,
            decision_trades,
            decision_snapshots,
            wallet_prior_launches,
            decision_window_seconds,
        )
        record.update(
            {
                "mint": mint,
                "launch_timestamp": launch_time,
                "launch_slot": int(launch["slot"]),
                "decision_window_seconds": decision_window_seconds,
            }
        )
        features.append(record)
        _update_wallet_graph(edge_stats, launch, decision_trades, participants)
        for wallet in participants:
            wallet_prior_launches[wallet] += 1

        session_end = session_end_for(launch_observed, sessions)
        fully_observed = session_end >= launch_observed + outcome_window_seconds * 1000
        outcomes.append(
            _launch_outcome(
                launch,
                outcome_trades,
                outcome_snapshots,
                outcome_window_seconds,
                fully_observed,
            )
        )

    edges = [
        {
            "source": source,
            "target": target,
            # Creator-to-buyer and same-launch links describe interaction, not
            # common control. Only same-transaction evidence receives a strong
            # entity-link weight here.
            "weight": values["shared_launches"] + 3 * values["same_transaction"],
            **values,
        }
        for (source, target), values in edge_stats.items()
    ]
    return ExtractionResult(features, outcomes, edges)


def _launch_features(
    launch: sqlite3.Row,
    trades: list[sqlite3.Row],
    snapshots: list[sqlite3.Row],
    wallet_prior_launches: dict[str, int],
    window_seconds: int,
) -> tuple[dict[str, float], set[str]]:
    buys = [trade for trade in trades if int(trade["is_buy"])]
    sells = [trade for trade in trades if not int(trade["is_buy"])]
    buyers = {str(trade["user"]) for trade in buys}
    sellers = {str(trade["user"]) for trade in sells}
    participants = buyers | sellers
    quote_by_buyer: dict[str, float] = defaultdict(float)
    slot_counts: dict[int, int] = defaultdict(int)
    quote_volume = buy_volume = sell_volume = creator_volume = 0.0
    creator_count = 0
    creator = str(launch["creator"])
    for trade in trades:
        volume = _quote_units(trade["quote_amount"], str(trade["quote_mint"]))
        quote_volume += volume
        slot_counts[int(trade["slot"])] += 1
        if int(trade["is_buy"]):
            buy_volume += volume
            quote_by_buyer[str(trade["user"])] += volume
        else:
            sell_volume += volume
        if str(trade["user"]) == creator:
            creator_count += 1
            creator_volume += volume

    sorted_buyer_volume = sorted(quote_by_buyer.values(), reverse=True)
    times_ms = sorted(int(trade["observed_at_ms"]) for trade in trades)
    intervals = [right - left for left, right in pairwise(times_ms)]
    initial_price = _price(launch["virtual_quote_reserves"], launch["virtual_token_reserves"])
    launch_observed = int(launch["launch_observed_at_ms"])
    timed_prices = [
        (
            int(trade["observed_at_ms"]) - launch_observed,
            _price(trade["virtual_quote_reserves"], trade["virtual_token_reserves"]),
        )
        for trade in trades
    ]
    timed_prices.extend(
        (
            int(snapshot["observed_at_ms"]) - launch_observed,
            _price(snapshot["virtual_quote_reserves"], snapshot["virtual_token_reserves"]),
        )
        for snapshot in snapshots
        if snapshot["virtual_quote_reserves"] is not None
        and snapshot["virtual_token_reserves"] is not None
    )
    prices = [price for _, price in sorted(timed_prices)]
    prior_counts = [wallet_prior_launches[wallet] for wallet in participants]
    record: dict[str, float] = {
        "is_mayhem_mode": float(launch["is_mayhem_mode"]),
        "is_cashback_enabled": float(launch["is_cashback_enabled"]),
        "quote_is_usdc": float(str(launch["quote_mint"]) == USDC_MINT),
        **launcher_flags(str(launch["uri"])),
        "log_initial_virtual_quote": math.log1p(int(launch["virtual_quote_reserves"])),
        "log_initial_real_tokens": math.log1p(int(launch["real_token_reserves"])),
        "trade_count": float(len(trades)),
        "buy_count": float(len(buys)),
        "sell_count": float(len(sells)),
        "buy_ratio": _float_ratio(len(buys), len(trades)),
        "unique_wallets": float(len(participants)),
        "unique_buyers": float(len(buyers)),
        "unique_sellers": float(len(sellers)),
        "round_trip_wallets": float(len(buyers & sellers)),
        "quote_volume": quote_volume,
        "buy_quote_volume": buy_volume,
        "sell_quote_volume": sell_volume,
        "net_quote_flow": buy_volume - sell_volume,
        "volume_per_second": quote_volume / window_seconds,
        "top1_buy_share": _float_ratio(sum(sorted_buyer_volume[:1]), buy_volume),
        "top3_buy_share": _float_ratio(sum(sorted_buyer_volume[:3]), buy_volume),
        "buy_wallet_hhi": _hhi(sorted_buyer_volume),
        "creator_trade_count": float(creator_count),
        "creator_quote_volume": creator_volume,
        "max_trades_same_slot": float(max(slot_counts.values(), default=0)),
        "slot_hhi": _hhi(slot_counts.values()),
        "first_trade_delay_seconds": float(
            max(0, int(trades[0]["observed_at_ms"]) - launch_observed) / 1000.0
            if trades
            else window_seconds
        ),
        "median_intertrade_ms": float(
            statistics.median(intervals) if intervals else window_seconds * 1000
        ),
        "curve_update_count": float(len(snapshots)),
        "repeat_wallet_share": _float_ratio(
            sum(value > 0 for value in prior_counts), len(prior_counts)
        ),
        "max_prior_wallet_launches": float(max(prior_counts, default=0)),
        "mean_prior_wallet_launches": float(statistics.mean(prior_counts) if prior_counts else 0),
        **_trajectory_metrics(prices, initial_price),
    }
    return record, participants


def _launch_outcome(
    launch: sqlite3.Row,
    trades: list[sqlite3.Row],
    snapshots: list[sqlite3.Row],
    window_seconds: int,
    fully_observed: bool,
) -> dict[str, object]:
    initial_price = _price(launch["virtual_quote_reserves"], launch["virtual_token_reserves"])
    timed_prices: list[tuple[float, float]] = [(0.0, initial_price)]
    launch_observed = int(launch["launch_observed_at_ms"])
    for trade in trades:
        timed_prices.append(
            (
                (int(trade["observed_at_ms"]) - launch_observed) / 1000.0,
                _price(trade["virtual_quote_reserves"], trade["virtual_token_reserves"]),
            )
        )
    for snapshot in snapshots:
        timed_prices.append(
            (
                (int(snapshot["observed_at_ms"]) - launch_observed) / 1000.0,
                _price(snapshot["virtual_quote_reserves"], snapshot["virtual_token_reserves"]),
            )
        )
    timed_prices = sorted((age, price) for age, price in timed_prices if price > 0)
    metrics = _trajectory_metrics([price for _, price in timed_prices[1:]], initial_price)
    peak_price = max(price for _, price in timed_prices)
    seconds_to_peak = next(age for age, price in timed_prices if price == peak_price)
    return {
        "mint": str(launch["mint"]),
        "outcome_window_seconds": window_seconds,
        "fully_observed": int(fully_observed),
        "peak_multiple": metrics["price_peak_multiple"],
        "final_multiple": metrics["price_final_multiple"],
        "max_drawdown": metrics["price_max_drawdown"],
        "seconds_to_peak": seconds_to_peak,
        "hit_1_2x": int(metrics["price_peak_multiple"] >= 1.2),
        "hit_1_4x": int(metrics["price_peak_multiple"] >= 1.4),
        "hit_2x": int(metrics["price_peak_multiple"] >= 2.0),
        "completed_curve": int(any(snapshot["complete"] for snapshot in snapshots)),
        "observed_updates": len(trades) + len(snapshots),
    }


def _update_wallet_graph(
    edges: dict[tuple[str, str], dict[str, int]],
    launch: sqlite3.Row,
    trades: list[sqlite3.Row],
    participants: set[str],
) -> None:
    # Cap weak co-participation edges to the most active wallets to avoid a
    # quadratic explosion on unusually busy launches.
    counts: dict[str, int] = defaultdict(int)
    by_signature: dict[str, set[str]] = defaultdict(set)
    for trade in trades:
        wallet = str(trade["user"])
        counts[wallet] += 1
        by_signature[str(trade["signature"])].add(wallet)
    top = sorted(participants, key=lambda wallet: counts[wallet], reverse=True)[:20]
    for index, source in enumerate(top):
        for target in top[index + 1 :]:
            pair = tuple(sorted((source, target)))
            edges[pair]["shared_launches"] += 1
    for wallets in by_signature.values():
        ordered = sorted(wallets)
        for index, source in enumerate(ordered):
            for target in ordered[index + 1 :]:
                edges[(source, target)]["same_transaction"] += 1
    creator = str(launch["creator"])
    for wallet in participants:
        if wallet != creator:
            edges[tuple(sorted((creator, wallet)))]["creator_link"] += 1
