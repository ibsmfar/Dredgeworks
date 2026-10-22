from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import sqlite3
import zlib
from collections import OrderedDict, defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Iterable, Sequence

from archive_day_shard import manifest_path
from archive_training_source import iter_day_pages
from backfill_daily import day_window
from bundle_state import (
    BUNDLE_STATE_VERSION,
)
from decode_enrichment_windows import (
    WSOL_MINT,
    decode_pool_state_with_reason,
    decode_swap_with_reason,
    transaction_signature,
)
from materialize_trajectory_v2 import USD_STABLECOIN_MINTS
from reference_market import CausalReferenceSeries, CompletedCandle
from spool_enrichment_pages import DEFAULT_SPOOL, decode_page_bytes, load_meta, window_dir

from .config import FeatureConfig
from .contracts import BundleEstimate, FunnelSnapshot, SwapEvent, Trajectory
from .execution import constant_product_buy_with_quote, constant_product_sell_tokens
from .features import CausalFeatureBuilder
from .trajectory import TrajectoryStore, trajectory_from_frames


SOURCE_POLICY = "causal_enrichment_v4_information"
DEFAULT_REPAIR_POLICY = "rl_campaign_repair_round1_v1"
TOKEN_SUPPLY_FALLBACK = 1_000_000_000.0
BUNDLE_REFRESH_SECONDS = 60
TRANSACTION_ORDER_CONTRACT = "raw-index-preferred-conflict-and-ambiguous-slot-rejected-v1"
# Capture in this child process, not once in a queue that may survive code edits.
# These hashes describe source files at import; the literal contract identifies
# the ordering semantics actually imported by this worker.
_SOURCE_ROOT = Path(__file__).resolve().parent.parent
MATERIALIZER_SOURCE_SHA256 = {
    name: hashlib.sha256((_SOURCE_ROOT / name).read_bytes()).hexdigest()
    for name in (
        "rl_trader/historical_materialize.py", "rl_trader/features.py",
        "rl_trader/contracts.py", "rl_trader/execution.py",
        "rl_trader/trajectory.py", "rl_trader/config.py",
        "ml_pipeline/decode_enrichment_windows.py",
        "ml_pipeline/archive_training_source.py",
        "core/base58.py", "core/reference_market.py",
    )
}


class RawTransactionReader:
    """Resolve retained SQLite payloads with a bounded, checksum-verified page cache."""

    def __init__(self, spool_roots: Sequence[Path] = (DEFAULT_SPOOL,)) -> None:
        self.spool_roots = tuple(spool_roots)
        self.pages: OrderedDict[tuple[str, str], list[dict]] = OrderedDict()

    def read(self, codec: str, blob: bytes, signature: str) -> dict:
        if codec == "zlib-json-v1":
            transaction = json.loads(zlib.decompress(blob))
        elif codec == "spool-page-ref-v1":
            reference = json.loads(blob)
            filename = str(reference["data_file"])
            if Path(filename).name != filename:
                raise ValueError("invalid spool reference filename")
            paths = [window_dir(root, str(reference["policy"]),
                                int(reference["window_id"])) / filename
                     for root in self.spool_roots]
            path = next((value for value in paths if value.is_file()), None)
            if path is None:
                raise FileNotFoundError(f"missing retained spool page: {paths}")
            key = (str(path), str(reference["sha256"]))
            transactions = self.pages.get(key)
            if transactions is None:
                compressed = path.read_bytes()
                if hashlib.sha256(compressed).hexdigest() != reference["sha256"]:
                    raise ValueError("spool reference checksum mismatch")
                meta = load_meta(path.parent / f"{int(reference['page_ordinal']):08d}.meta.json")
                if meta.data_file != filename or meta.sha256 != reference["sha256"]:
                    raise ValueError("spool reference metadata mismatch")
                transactions = decode_page_bytes(compressed, meta.compression_codec)["transactions"]
                self.pages[key] = transactions
                if len(self.pages) > 8:
                    self.pages.popitem(last=False)
            self.pages.move_to_end(key)
            offset = int(reference["transaction_offset"])
            if not 0 <= offset < len(transactions):
                raise ValueError("spool transaction offset outside page")
            transaction = transactions[offset]
        else:
            raise ValueError(f"unsupported exact transaction codec: {codec}")
        if transaction_signature(transaction) != signature:
            raise ValueError("retained transaction signature mismatch")
        return transaction


@dataclass(frozen=True)
class HistoricalGateConfig:
    minimum_market_cap_usd: float = 120_000.0
    maximum_market_cap_usd: float = 7_000_000.0
    absolute_buy_volume_5m_usd: float = 10_000.0
    buy_volume_to_market_cap: float = 0.005
    minimum_buy_share: float = 0.48
    rolling_seconds: int = 300


@dataclass(frozen=True)
class HistoricalRetirementConfig:
    market_cap_floor_usd: float = 70_000.0
    seconds_below_floor: int = 300
    seconds_without_meaningful_volume: int = 1_800
    rolling_seconds: int = 300
    absolute_volume_usd: float = 10_000.0
    volume_to_market_cap: float = 0.005


@dataclass(frozen=True)
class CandidateSeed:
    mint: str
    pool: str
    migrated_epoch: int
    trigger_epoch: int


@dataclass(frozen=True)
class OrderedSwap:
    event: SwapEvent
    transaction_index: int
    token_reserve: float
    quote_reserve_usd: float

    @property
    def epoch(self) -> int:
        return self.event.timestamp_ms // 1_000

    @property
    def order_key(self) -> tuple[int, int, int, str]:
        return (
            self.event.timestamp_ms,
            self.event.slot,
            self.transaction_index,
            self.event.signature,
        )


@dataclass(frozen=True)
class OrderedPoolState:
    signature: str
    timestamp_ms: int
    slot: int
    transaction_index: int
    token_reserve: float
    quote_reserve_usd: float

    @property
    def epoch(self) -> int:
        return self.timestamp_ms // 1_000

    @property
    def order_key(self) -> tuple[int, int, int, str]:
        return (self.timestamp_ms, self.slot, self.transaction_index, self.signature)

    @property
    def price_usd(self) -> float:
        if self.token_reserve <= 0 or self.quote_reserve_usd <= 0:
            return 0.0
        return self.quote_reserve_usd / self.token_reserve


@dataclass(frozen=True)
class Activation:
    swap_index: int
    epoch: int
    price_usd: float
    market_cap_usd: float
    liquidity_usd: float
    rolling_buy_usd: float
    rolling_sell_usd: float
    buy_share: float


@dataclass(frozen=True)
class CoverageInterval:
    start_epoch: int
    end_epoch_exclusive: int


class CoverageLedger:
    """Proves a span from exact windows or coarse buckets known to be empty."""

    def __init__(
        self,
        exact_intervals: Iterable[tuple[int, int]],
        coarse_buckets: Iterable[tuple[int, int]],
        *,
        bucket_seconds: int = 300,
        known_zero_before_epoch: int | None = None,
    ) -> None:
        merged: list[list[int]] = []
        for start, end in sorted(set(exact_intervals)):
            if start >= end:
                raise ValueError("coverage interval is empty")
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            else:
                merged[-1][1] = max(merged[-1][1], end)
        self.exact = tuple(CoverageInterval(*row) for row in merged)
        self.starts = tuple(row.start_epoch for row in self.exact)
        self.coarse = {int(start): int(count) for start, count in coarse_buckets}
        self.bucket_seconds = bucket_seconds
        self.known_zero_before_epoch = known_zero_before_epoch

    def _exactly_covers(self, start: int, end: int) -> bool:
        index = bisect.bisect_right(self.starts, start) - 1
        return index >= 0 and self.exact[index].end_epoch_exclusive >= end

    def complete(self, start: int, end: int) -> bool:
        if start >= end:
            return True
        cursor = start
        while cursor < end:
            if (
                self.known_zero_before_epoch is not None
                and cursor < self.known_zero_before_epoch
            ):
                cursor = min(end, self.known_zero_before_epoch)
                continue
            bucket = cursor - cursor % self.bucket_seconds
            segment_end = min(end, bucket + self.bucket_seconds)
            if self._exactly_covers(cursor, segment_end):
                cursor = segment_end
                continue
            if self.coarse.get(bucket) == 0:
                cursor = segment_end
                continue
            return False
        return True


class ReferenceBook:
    """One continuous SOL/USD book, independent of a coin's migration date."""

    def __init__(self, series: CausalReferenceSeries) -> None:
        self.series = series

    @classmethod
    def load(cls, root: Path) -> "ReferenceBook":
        paths = sorted(root.glob("sol_usd_*_context6h.json"))
        first = root / "sol_usd_2026-08-04.json"
        if first.is_file():
            paths.insert(0, first)
        if not paths:
            raise RuntimeError(f"no SOL/USD reference files under {root}")
        candles: dict[int, CompletedCandle] = {}
        for path in paths:
            payload = json.loads(path.read_text())
            seconds = int(payload["granularity_seconds"])
            for row in payload["candles"]:
                candle = CompletedCandle(int(row["start_epoch"]), seconds, float(row["close_usd"]))
                previous = candles.get(candle.start_epoch)
                if previous is not None and not math.isclose(
                    previous.close_usd, candle.close_usd, rel_tol=1e-9, abs_tol=1e-9
                ):
                    raise RuntimeError(
                        f"conflicting SOL/USD candle at {candle.start_epoch}: {path}"
                    )
                candles[candle.start_epoch] = candle
        return cls(CausalReferenceSeries(list(candles.values())))

    def usd(self, epoch: int) -> float:
        return self.series.at_or_before(epoch)


class BundleTimeline:
    """Efficient causal replay of launch-attributed wallet balances."""

    def __init__(
        self,
        *,
        total_supply: float,
        launch_supply_pct: float,
        wallet_count: int,
        complete_through_epoch: int,
        initial_balances: dict[str, float],
        balance_events: Sequence[tuple[int, int, int, str, str, float]],
    ) -> None:
        self.total_supply = total_supply
        self.launch_supply_pct = launch_supply_pct
        self.wallet_count = wallet_count
        self.complete_through_epoch = complete_through_epoch
        self.balances = dict(initial_balances)
        self.remaining = sum(initial_balances.values())
        self.events = tuple(sorted(balance_events))
        self.cursor = 0
        self.last_epoch = -1

    def estimate(self, epoch: int) -> BundleEstimate:
        if epoch < self.last_epoch:
            raise ValueError("bundle timeline cannot move backward")
        if epoch > self.complete_through_epoch:
            raise ValueError("bundle state is not causally available")
        while self.cursor < len(self.events) and self.events[self.cursor][0] <= epoch:
            _event_epoch, _slot, _index, _signature, account, post_balance = self.events[self.cursor]
            self.remaining += post_balance - self.balances.get(account, 0.0)
            self.balances[account] = post_balance
            self.cursor += 1
        self.last_epoch = epoch
        remaining_pct = min(
            self.launch_supply_pct,
            max(0.0, self.remaining / self.total_supply * 100.0),
        )
        return BundleEstimate(
            launch_supply_pct=self.launch_supply_pct,
            remaining_supply_pct=remaining_pct,
            recently_sold_or_transferred_pct=max(
                0.0, self.launch_supply_pct - remaining_pct
            ),
            attributed_wallet_count=self.wallet_count,
            calculated_at_ms=epoch * 1_000,
            estimator_version=f"historical-{BUNDLE_STATE_VERSION}",
        )


def find_activation(
    swaps: Sequence[OrderedSwap],
    seed_epoch: int,
    total_supply: float,
    coverage: CoverageLedger,
    config: HistoricalGateConfig | None = None,
) -> Activation | None:
    gate = config or HistoricalGateConfig()
    trailing: deque[tuple[int, float, str]] = deque()
    buy = sell = 0.0
    for index, row in enumerate(swaps):
        epoch = row.epoch
        if epoch < seed_epoch - gate.rolling_seconds:
            continue
        side = row.event.side
        amount = row.event.quote_usd
        trailing.append((epoch, amount, side))
        if side == "buy":
            buy += amount
        else:
            sell += amount
        lower = epoch - gate.rolling_seconds
        while trailing and trailing[0][0] < lower:
            old_epoch, old_amount, old_side = trailing.popleft()
            if old_side == "buy":
                buy -= old_amount
            else:
                sell -= old_amount
        if epoch < seed_epoch or not coverage.complete(lower, epoch + 1):
            continue
        mcap = row.event.price_usd * total_supply
        gross = buy + sell
        share = buy / gross if gross else 0.0
        if not gate.minimum_market_cap_usd <= mcap <= gate.maximum_market_cap_usd:
            continue
        if buy < max(
            gate.absolute_buy_volume_5m_usd,
            gate.buy_volume_to_market_cap * mcap,
        ):
            continue
        if share < gate.minimum_buy_share:
            continue
        return Activation(
            swap_index=index,
            epoch=epoch,
            price_usd=row.event.price_usd,
            market_cap_usd=mcap,
            liquidity_usd=2.0 * row.quote_reserve_usd,
            rolling_buy_usd=buy,
            rolling_sell_usd=sell,
            buy_share=share,
        )
    return None


def _bundle_timeline(connection: sqlite3.Connection, mint: str) -> BundleTimeline:
    fingerprint = connection.execute(
        "SELECT total_supply,initial_bundled_supply_pct,initial_cluster_wallet_count "
        "FROM bundle_fingerprints WHERE mint=?",
        (mint,),
    ).fetchone()
    coverage = connection.execute(
        "SELECT complete_through_epoch,accounts_truncated,owner_discovery_complete,"
        "transfer_history_complete,status FROM bundle_state_coverage WHERE mint=?",
        (mint,),
    ).fetchone()
    if fingerprint is None:
        raise ValueError("missing launch bundle fingerprint")
    launch_pct = float(fingerprint[1])
    if launch_pct > 0 and (coverage is None or str(coverage[4]) != "complete"):
        raise ValueError("bundle wallet history is not complete")
    accounts = {
        str(row[1]): float(row[2])
        for row in connection.execute(
            "SELECT owner,token_account,initial_tokens FROM bundle_initial_accounts WHERE mint=?",
            (mint,),
        )
    }
    if launch_pct > 0 and not accounts:
        raise ValueError("launch bundle accounts are missing")
    balances = [
        (
            int(row[0]), int(row[1]), int(row[2]), str(row[3]), str(row[4]), float(row[5])
        )
        for row in connection.execute(
            "SELECT epoch,slot,transaction_index,signature,token_account,post_balance "
            "FROM bundle_balance_events WHERE mint=? ORDER BY epoch,slot,transaction_index,signature,token_account",
            (mint,),
        )
    ]
    return BundleTimeline(
        total_supply=float(fingerprint[0]),
        launch_supply_pct=launch_pct,
        wallet_count=int(fingerprint[2]),
        complete_through_epoch=(
            int(coverage[0]) if coverage is not None else 2**63 - 1
        ),
        initial_balances=accounts,
        balance_events=balances,
    )


def materialize_terminal_campaign(
    seed: CandidateSeed,
    swaps: Sequence[OrderedSwap],
    coverage: CoverageLedger,
    connection: sqlite3.Connection,
    *,
    horizon_end_epoch: int,
    gate_config: HistoricalGateConfig | None = None,
    retirement_config: HistoricalRetirementConfig | None = None,
    feature_config: FeatureConfig | None = None,
    pool_states: Sequence[OrderedPoolState] = (),
) -> tuple[Trajectory | None, dict[str, object]]:
    ordered = sorted(swaps, key=lambda row: row.order_key)
    if len({row.event.signature for row in ordered}) != len(ordered):
        raise ValueError("historical swap signatures must be unique")
    ordered_states = sorted(pool_states, key=lambda row: row.order_key)
    validate_transaction_order(ordered, ordered_states)
    if len({row.signature for row in ordered_states}) != len(ordered_states):
        raise ValueError("historical pool-state signatures must be unique")
    timeline = _bundle_timeline(connection, seed.mint)
    total_supply = timeline.total_supply
    activation = find_activation(
        ordered, seed.trigger_epoch, total_supply, coverage, gate_config
    )
    if activation is None:
        return None, {"status": "no_current_gate_activation"}
    start_epoch = activation.epoch + 1
    if horizon_end_epoch <= start_epoch:
        return None, {"status": "needs_extension", "activation_epoch": activation.epoch}

    retirement = retirement_config or HistoricalRetirementConfig()
    features = feature_config or FeatureConfig()
    bundle = timeline.estimate(activation.epoch)
    current_bundle = bundle
    next_bundle_refresh = activation.epoch + BUNDLE_REFRESH_SECONDS
    snapshot = FunnelSnapshot(
        activation.epoch * 1_000,
        "historical_helius",
        activation.market_cap_usd,
        activation.liquidity_usd,
        activation.rolling_buy_usd,
        activation.rolling_sell_usd,
        activation.buy_share,
    )
    builder = CausalFeatureBuilder(snapshot, bundle, features)

    by_second: dict[int, list[OrderedSwap]] = defaultdict(list)
    for index, row in enumerate(ordered):
        if (
            index <= activation.swap_index
            or row.epoch <= activation.epoch
            or row.epoch >= horizon_end_epoch
        ):
            continue
        # Match the live collector: a trigger can happen midway through a UTC
        # second, so the partial activation bucket is excluded and observation
        # begins at the next complete second.
        by_second[row.epoch].append(row)
    states_by_second: dict[int, list[OrderedPoolState]] = defaultdict(list)
    for row in ordered_states:
        if row.epoch <= activation.epoch or row.epoch >= horizon_end_epoch:
            continue
        states_by_second[row.epoch].append(row)
    state = ordered[activation.swap_index]
    price = state.event.price_usd
    token_reserve = state.token_reserve
    quote_reserve = state.quote_reserve_usd
    # The partial activation second is excluded from flow features, but its
    # final reserves are already known when the first complete second starts.
    # In particular, never resurrect liquidity removed just after the trigger.
    initial_states = [row for row in ordered_states if row.epoch <= activation.epoch]
    initial_swaps = [row for row in ordered if row.epoch <= activation.epoch]
    if initial_states and initial_states[-1].order_key >= state.order_key:
        latest = initial_states[-1]
        price, token_reserve, quote_reserve = latest.price_usd, latest.token_reserve, latest.quote_reserve_usd
    elif initial_swaps:
        latest_swap = initial_swaps[-1]
        price, token_reserve, quote_reserve = latest_swap.event.price_usd, latest_swap.token_reserve, latest_swap.quote_reserve_usd
    rolling: deque[tuple[int, float]] = deque(
        (row.epoch, row.event.quote_usd)
        for row in initial_swaps
        if activation.epoch - retirement.rolling_seconds <= row.epoch
    )
    rolling_total = sum(amount for _, amount in rolling)
    below_since: int | None = activation.epoch if activation.market_cap_usd < retirement.market_cap_floor_usd else None
    quiet_since: int | None = None
    frames = []
    retired_reason: str | None = None
    retired_epoch: int | None = None

    for epoch in range(start_epoch, horizon_end_epoch):
        # Coverage after a genuine terminal event is irrelevant. Coverage
        # missing before termination is never interpreted as inactivity.
        if not coverage.complete(epoch, epoch + 1):
            return None, {"status": "missing_market_coverage", "activation_epoch": activation.epoch,
                          "first_uncovered_epoch": epoch}
        second_rows = by_second.get(epoch, [])
        second_states = states_by_second.get(epoch, [])
        if second_states:
            latest_pool_state = second_states[-1]
            price = latest_pool_state.price_usd
            token_reserve = latest_pool_state.token_reserve
            quote_reserve = latest_pool_state.quote_reserve_usd
        elif second_rows:
            # Compatibility for synthetic/legacy unit inputs. Production
            # archive materialization supplies a state for every decoded swap.
            state = second_rows[-1]
            price = state.event.price_usd
            token_reserve = state.token_reserve
            quote_reserve = state.quote_reserve_usd
        if second_rows:
            for row in second_rows:
                rolling.append((epoch, row.event.quote_usd))
                rolling_total += row.event.quote_usd
        lower = epoch - retirement.rolling_seconds
        while rolling and rolling[0][0] < lower:
            _, amount = rolling.popleft()
            rolling_total -= amount
        market_cap = price * total_supply
        meaningful = max(
            retirement.absolute_volume_usd,
            retirement.volume_to_market_cap * market_cap,
        )
        if market_cap < retirement.market_cap_floor_usd:
            below_since = epoch if below_since is None else below_since
        else:
            below_since = None
        if rolling_total < meaningful:
            quiet_since = epoch if quiet_since is None else quiet_since
        else:
            quiet_since = None

        if epoch >= next_bundle_refresh:
            current_bundle = timeline.estimate(epoch)
            next_bundle_refresh = epoch + BUNDLE_REFRESH_SECONDS
        buy = constant_product_buy_with_quote(
            features.standardized_trade_usd, token_reserve, quote_reserve
        )
        sell = constant_product_sell_tokens(
            features.standardized_trade_usd / max(price, 1e-12),
            token_reserve,
            quote_reserve,
        )
        frames.append(builder.push_second(
            epoch * 1_000,
            [row.event for row in second_rows],
            market_cap_usd=market_cap,
            liquidity_usd=2.0 * quote_reserve,
            mark_price_usd=price,
            buy_price_usd=buy.average_price_usd if buy else 0.0,
            sell_price_usd=sell.average_price_usd if sell else 0.0,
            token_reserve=token_reserve,
            quote_reserve_usd=quote_reserve,
            executable_buy=buy is not None,
            executable_sell=sell is not None,
            collector_healthy=True,
            bundle=current_bundle,
        ))
        if below_since is not None and epoch - below_since + 1 >= retirement.seconds_below_floor:
            retired_reason = "five_minutes_below_70k"
            retired_epoch = epoch
            break
        if quiet_since is not None and epoch - quiet_since + 1 >= retirement.seconds_without_meaningful_volume:
            retired_reason = "thirty_minutes_without_meaningful_volume"
            retired_epoch = epoch
            break

    if retired_reason is None:
        return None, {
            "status": "needs_extension",
            "activation_epoch": activation.epoch,
            "complete_through_epoch": horizon_end_epoch,
        }
    trajectory = trajectory_from_frames(
        f"historical-{seed.mint}-{activation.epoch}",
        seed.mint,
        "historical_helius",
        features.schema_version,
        builder.names,
        frames,
        snapshot,
        bundle,
        retired_reason,
    )
    return trajectory, {
        "status": "terminal",
        "activation_epoch": activation.epoch,
        "retired_epoch": retired_epoch,
        "retirement_reason": retired_reason,
        "seconds": len(frames),
    }


def load_candidates(path: Path, migration_start: int, migration_end: int) -> list[CandidateSeed]:
    payload = json.loads(path.read_text())
    return [
        CandidateSeed(
            str(row["mint"]), str(row["pool"]), int(row["migrated_epoch"]), int(row["trigger_epoch"])
        )
        for row in payload["candidates_detail"]
        if migration_start <= int(row["migrated_epoch"]) < migration_end
    ]


def load_coverage(
    connection: sqlite3.Connection,
    mint: str,
    policies: Sequence[str],
    start: int,
    end: int,
    *,
    known_zero_before_epoch: int | None = None,
    verified_archive_windows: set[int] | None = None,
    database_completed_policies: Sequence[str] | None = None,
) -> CoverageLedger:
    placeholders = ",".join("?" for _ in policies)
    rows = connection.execute(
        f"SELECT w.id,w.start_epoch,w.end_epoch_exclusive,s.status,w.policy_version FROM enrichment_windows w "
        "LEFT JOIN enrichment_window_scans s ON s.window_id=w.id "
        f"WHERE w.mint=? AND w.policy_version IN ({placeholders}) AND w.end_epoch_exclusive>? "
        "AND w.start_epoch<? ORDER BY w.start_epoch",
        (mint, *policies, start, end),
    ).fetchall()
    # Planned intervals are promises, not observations. External archive jobs
    # leave SQLite status planned, so only successfully verified archive IDs
    # may substitute for a completed database scan.
    database_policies = set(policies if database_completed_policies is None else database_completed_policies)
    intervals = [(int(row[1]), int(row[2])) for row in rows
                 if (row[3] == "complete" and row[4] in database_policies)
                 or int(row[0]) in (verified_archive_windows or set())]
    buckets = connection.execute(
        "SELECT bucket_start_epoch,transaction_count FROM pool_activity_buckets "
        "WHERE mint=? AND bucket_seconds=300 AND bucket_start_epoch>=? "
        "AND bucket_start_epoch<? ORDER BY bucket_start_epoch",
        (mint, start - start % 300, end),
    ).fetchall()
    return CoverageLedger(
        intervals,
        buckets,
        known_zero_before_epoch=known_zero_before_epoch,
    )


def _windows_for_day(
    connection: sqlite3.Connection, policy: str, lower: int, upper: int
) -> dict[int, tuple[str, str, str]]:
    return {
        int(row[0]): (str(row[1]), str(row[2]), str(row[3] or WSOL_MINT))
        for row in connection.execute(
            "SELECT w.id,w.mint,w.pool,g.quote_mint FROM enrichment_windows w "
            "JOIN graduated_mints g ON g.mint=w.mint WHERE w.policy_version=? "
            "AND g.migrated_epoch>=? AND g.migrated_epoch<? ORDER BY w.id",
            (policy, lower, upper),
        )
    }


def _source_options(archive_root: Path, process_date: date, aug4_cache: Path) -> tuple[Path | None, Path | None]:
    day_manifest = manifest_path(archive_root, SOURCE_POLICY, process_date)
    cache_dir = archive_root / "legacy_refetch_cache" / SOURCE_POLICY / process_date.isoformat()
    cache = cache_dir / "cache.manifest.json"
    snapshot = cache_dir / "legacy-completion.json"
    if process_date == date(2026, 8, 4):
        cache = aug4_cache
        snapshot = None
    if day_manifest.is_file():
        return snapshot if snapshot and snapshot.is_file() else None, cache if cache.is_file() else None
    if not snapshot or not snapshot.is_file() or not cache.is_file():
        raise RuntimeError(f"missing source archive for {process_date}")
    return snapshot, cache


def archive_window_identity(connection: sqlite3.Connection, window_id: int, policy: str) -> tuple[str, str, str]:
    # Archive membership was frozen at collection time. A later discovery can
    # revise graduated_mints.migrated_epoch, so today's date-filtered lookup is
    # not authoritative for whether an older archived window exists.
    row = connection.execute(
        "SELECT w.mint,w.pool,g.quote_mint,w.policy_version FROM enrichment_windows w "
        "JOIN graduated_mints g ON g.mint=w.mint WHERE w.id=?", (window_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"archive window absent from universe DB: {window_id}")
    if row[3] != policy:
        raise RuntimeError(f"archive window policy mismatch: {window_id}")
    return str(row[0]), str(row[1]), str(row[2] or WSOL_MINT)


def transaction_order_index(transaction: dict, database_index: int = -1) -> int:
    """The raw provider record is authoritative over legacy default -1 metadata."""
    source = transaction.get("transactionIndex")
    source_index = int(source) if source is not None else -1
    if source_index >= 0 and database_index >= 0 and source_index != database_index:
        raise ValueError("raw/database transaction order conflict")
    return source_index if source_index >= 0 else database_index


def validate_transaction_order(swaps, states) -> None:
    slots: dict[int, dict[str, int]] = {}
    for row in (*swaps, *states):
        event = row.event if isinstance(row, OrderedSwap) else row
        previous = slots.setdefault(event.slot, {}).setdefault(event.signature, row.transaction_index)
        if previous != row.transaction_index:
            raise ValueError("swap/pool-state transaction order conflict")
    for slot, transactions in slots.items():
        if len(transactions) <= 1:
            continue
        indices = list(transactions.values())
        if min(indices) < 0 or len(set(indices)) != len(indices):
            raise ValueError(f"unverified within-slot transaction order at slot {slot}")


def load_day_market_data(
    connection: sqlite3.Connection,
    archive_root: Path,
    process_date: date,
    candidates: Sequence[CandidateSeed],
    reference: ReferenceBook,
    archive_policies: Sequence[str],
    aug4_cache: Path,
    policy_roots: dict[str, Path] | None = None,
    verified_archive_windows: set[int] | None = None,
) -> tuple[dict[str, list[OrderedSwap]], dict[str, list[OrderedPoolState]]]:
    bounds = day_window(process_date, "America/Toronto")
    wanted = {row.mint for row in candidates}
    result: dict[str, list[OrderedSwap]] = defaultdict(list)
    states: dict[str, list[OrderedPoolState]] = defaultdict(list)
    seen: dict[str, set[str]] = defaultdict(set)
    for policy in archive_policies:
        root = (policy_roots or {}).get(policy, archive_root)
        windows = _windows_for_day(connection, policy, bounds.start_epoch, bounds.end_epoch_exclusive)
        if not windows:
            continue
        kwargs: dict[str, object] = {}
        if policy == SOURCE_POLICY:
            snapshot, cache = _source_options(root, process_date, aug4_cache)
            kwargs["legacy_snapshot"] = snapshot
            kwargs["legacy_cache_manifest"] = cache
        for page in iter_day_pages(
            archive_root=root,
            policy=policy,
            process_date=process_date,
            **kwargs,
        ):
            if verified_archive_windows is not None:
                verified_archive_windows.add(page.window_id)
            identity = windows.get(page.window_id)
            if identity is None:
                identity = archive_window_identity(connection, page.window_id, policy)
                windows[page.window_id] = identity
            mint, pool, quote_mint = identity
            if mint not in wanted:
                continue
            for transaction in page.transactions:
                signature = transaction_signature(transaction)
                if not signature or signature in seen[mint]:
                    continue
                pool_state, _state_reason = decode_pool_state_with_reason(
                    transaction, mint, pool, quote_mint
                )
                swap, _reason = decode_swap_with_reason(transaction, mint, pool, quote_mint)
                if pool_state is None and swap is None:
                    continue
                decoded_quote_mint = (
                    pool_state.quote_mint if pool_state is not None else swap.quote_mint
                )
                decoded_epoch = (
                    pool_state.block_time if pool_state is not None else swap.block_time
                )
                if decoded_quote_mint == WSOL_MINT:
                    sol_usd = reference.usd(decoded_epoch)
                elif decoded_quote_mint in USD_STABLECOIN_MINTS:
                    sol_usd = 1.0
                else:
                    raise RuntimeError(
                        f"unsupported quote mint for historical replay: {decoded_quote_mint}"
                    )
                transaction_index = transaction_order_index(transaction)
                if pool_state is not None:
                    states[mint].append(OrderedPoolState(
                        pool_state.signature,
                        pool_state.block_time * 1_000,
                        pool_state.slot,
                        transaction_index,
                        pool_state.token_reserve,
                        pool_state.quote_reserve * sol_usd,
                    ))
                if swap is not None:
                    price_quote = swap.pool_mid_price_quote or swap.pool_price_quote or swap.execution_price_quote
                    event = SwapEvent(
                        timestamp_ms=swap.block_time * 1_000,
                        signature=swap.signature,
                        slot=swap.slot,
                        mint=mint,
                        pool=pool,
                        side=swap.side,
                        token_amount=swap.token_amount,
                        quote_usd=swap.quote_amount * sol_usd,
                        price_usd=price_quote * sol_usd,
                        trader=swap.trader,
                        token_reserve=swap.pool_token_reserve,
                        quote_reserve_usd=swap.pool_quote_reserve * sol_usd,
                    )
                    result[mint].append(OrderedSwap(
                        event,
                        transaction_index,
                        swap.pool_token_reserve,
                        swap.pool_quote_reserve * sol_usd,
                    ))
                seen[mint].add(signature)
    for rows in result.values():
        rows.sort(key=lambda item: item.order_key)
    for rows in states.values():
        rows.sort(key=lambda item: item.order_key)
    return result, states


def load_day_swaps(
    connection: sqlite3.Connection,
    archive_root: Path,
    process_date: date,
    candidates: Sequence[CandidateSeed],
    reference: ReferenceBook,
    archive_policies: Sequence[str],
    aug4_cache: Path,
) -> dict[str, list[OrderedSwap]]:
    """Compatibility wrapper for gate discovery, which needs swaps only."""
    return load_day_market_data(
        connection, archive_root, process_date, candidates, reference,
        archive_policies, aug4_cache,
    )[0]


def load_mint_swaps_from_database(
    connection: sqlite3.Connection,
    mint: str,
    pool: str,
    reference: ReferenceBook,
    policies: Sequence[str],
) -> list[OrderedSwap]:
    """Load one mint's already-imported swaps without materializing a whole day.

    This path is intended for completed exact-data days whose Helius responses
    are already in ``exact_transactions``/``exact_swaps``.  The exact-swaps
    table deliberately omits pool reserves, so these rows are suitable for
    gate discovery only.  Candidate trajectory materialization must still
    decode the retained raw transaction blobs (or a verified HSP3 archive).
    """
    if not policies:
        raise ValueError("at least one exact-data policy is required")
    placeholders = ",".join("?" for _ in policies)
    intervals = [
        (int(start), int(end))
        for start, end in connection.execute(
            f"SELECT start_epoch,end_epoch_exclusive FROM enrichment_windows "
            f"WHERE mint=? AND pool=? AND policy_version IN ({placeholders}) "
            "ORDER BY start_epoch,end_epoch_exclusive",
            (mint, pool, *policies),
        )
    ]
    if not intervals:
        return []
    merged: list[list[int]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    rows = connection.execute(
        "SELECT signature,block_time,slot,side,token_amount,quote_mint,"
        "quote_amount,execution_price_quote,pool_price_quote,trader "
        "FROM exact_swaps WHERE mint=? AND pool=? AND block_time>=? "
        "AND block_time<? ORDER BY block_time,slot,signature",
        (mint, pool, merged[0][0], merged[-1][1]),
    )
    result: list[OrderedSwap] = []
    interval_index = 0
    for row in rows:
        epoch = int(row[1])
        while interval_index < len(merged) and epoch >= merged[interval_index][1]:
            interval_index += 1
        if interval_index >= len(merged):
            break
        if epoch < merged[interval_index][0]:
            continue
        quote_mint = str(row[5])
        if quote_mint == WSOL_MINT:
            quote_usd = reference.usd(epoch)
        elif quote_mint in USD_STABLECOIN_MINTS:
            quote_usd = 1.0
        else:
            raise RuntimeError(
                f"unsupported quote mint for historical discovery: {quote_mint}"
            )
        price_quote = float(row[8]) if row[8] is not None else float(row[7])
        event = SwapEvent(
            timestamp_ms=epoch * 1_000,
            signature=str(row[0]),
            slot=int(row[2]),
            mint=mint,
            pool=pool,
            side=str(row[3]),
            token_amount=float(row[4]),
            quote_usd=float(row[6]) * quote_usd,
            price_usd=price_quote * quote_usd,
            trader=str(row[9] or ""),
            token_reserve=0.0,
            quote_reserve_usd=0.0,
        )
        result.append(OrderedSwap(event, -1, 0.0, 0.0))
    return result


def load_mint_raw_market_data_from_database(
    connection: sqlite3.Connection,
    mint: str,
    pool: str,
    reference: ReferenceBook,
    policies: Sequence[str],
    reader: RawTransactionReader | None = None,
    *,
    start_epoch: int | None = None,
    end_epoch_exclusive: int | None = None,
    already_decoded: CoverageLedger | None = None,
) -> tuple[list[OrderedSwap], list[OrderedPoolState]]:
    """Decode swaps and all reserve changes from retained transaction payloads."""
    if not policies:
        return [], []
    reader = reader or RawTransactionReader()
    placeholders = ",".join("?" for _ in policies)
    intervals = [
        (int(start), int(end))
        for start, end in connection.execute(
            f"SELECT start_epoch,end_epoch_exclusive FROM enrichment_windows "
            f"WHERE mint=? AND pool=? AND policy_version IN ({placeholders}) "
            "ORDER BY start_epoch,end_epoch_exclusive",
            (mint, pool, *policies),
        )
    ]
    if not intervals:
        return [], []
    quote_row = connection.execute(
        "SELECT COALESCE(quote_mint,?) FROM graduated_mints WHERE mint=?",
        (WSOL_MINT, mint),
    ).fetchone()
    if quote_row is None:
        raise RuntimeError(f"graduated mint is absent from universe: {mint}")
    quote_mint = str(quote_row[0])
    merged: list[list[int]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    result: list[OrderedSwap] = []
    states: list[OrderedPoolState] = []
    interval_index = 0
    lower_bound = max(merged[0][0], start_epoch) if start_epoch is not None else merged[0][0]
    upper_bound = min(merged[-1][1], end_epoch_exclusive) if end_epoch_exclusive is not None else merged[-1][1]
    for row in connection.execute(
        "SELECT raw_codec,raw_blob,transaction_index,block_time,signature FROM exact_transactions "
        "WHERE mint=? AND pool=? AND block_time>=? AND block_time<? "
        "ORDER BY block_time,slot,transaction_index,signature",
        (mint, pool, lower_bound, upper_bound),
    ):
        epoch = int(row[3])
        while interval_index < len(merged) and epoch >= merged[interval_index][1]:
            interval_index += 1
        if interval_index >= len(merged):
            break
        if epoch < merged[interval_index][0]:
            continue
        if already_decoded is not None and already_decoded.complete(epoch, epoch + 1):
            continue
        transaction = reader.read(str(row[0]), bytes(row[1]), str(row[4]))
        transaction_index = transaction_order_index(transaction, int(row[2]))
        pool_state, _state_reason = decode_pool_state_with_reason(
            transaction, mint, pool, quote_mint
        )
        swap, _reason = decode_swap_with_reason(transaction, mint, pool, quote_mint)
        if pool_state is None and swap is None:
            continue
        decoded_quote_mint = (
            pool_state.quote_mint if pool_state is not None else swap.quote_mint
        )
        decoded_epoch = pool_state.block_time if pool_state is not None else swap.block_time
        if decoded_quote_mint == WSOL_MINT:
            quote_usd = reference.usd(decoded_epoch)
        elif decoded_quote_mint in USD_STABLECOIN_MINTS:
            quote_usd = 1.0
        else:
            raise RuntimeError(
                f"unsupported quote mint for historical replay: {decoded_quote_mint}"
            )
        if pool_state is not None:
            states.append(OrderedPoolState(
                pool_state.signature,
                pool_state.block_time * 1_000,
                pool_state.slot,
                transaction_index,
                pool_state.token_reserve,
                pool_state.quote_reserve * quote_usd,
            ))
        if swap is None:
            continue
        price_quote = (
            swap.pool_mid_price_quote
            or swap.pool_price_quote
            or swap.execution_price_quote
        )
        event = SwapEvent(
            timestamp_ms=swap.block_time * 1_000,
            signature=swap.signature,
            slot=swap.slot,
            mint=mint,
            pool=pool,
            side=swap.side,
            token_amount=swap.token_amount,
            quote_usd=swap.quote_amount * quote_usd,
            price_usd=price_quote * quote_usd,
            trader=swap.trader,
            token_reserve=swap.pool_token_reserve,
            quote_reserve_usd=swap.pool_quote_reserve * quote_usd,
        )
        result.append(OrderedSwap(
            event,
            transaction_index,
            swap.pool_token_reserve,
            swap.pool_quote_reserve * quote_usd,
        ))
    return result, states


def load_mint_raw_swaps_from_database(
    connection: sqlite3.Connection,
    mint: str,
    pool: str,
    reference: ReferenceBook,
    policies: Sequence[str],
) -> list[OrderedSwap]:
    """Compatibility wrapper returning reserve-complete swaps only."""
    return load_mint_raw_market_data_from_database(
        connection, mint, pool, reference, policies
    )[0]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build terminal RL trajectories from repaired Helius archives")
    parser.add_argument("--universe-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--archive-root", type=Path, default=Path("/Volumes/Seagate Backup Plus Drive/ML"))
    parser.add_argument("--policy-archive-root", action="append", default=[],
                        metavar="POLICY=PATH", help="Override archive root for one policy")
    parser.add_argument("--spool-root", type=Path, action="append",
                        help="Retained page roots used to resolve SQLite references")
    parser.add_argument("--horizon-seconds", type=int, default=3600)
    parser.add_argument("--candidate-manifest", type=Path, required=True)
    parser.add_argument("--reference-root", type=Path, default=Path("data/ml_model/daily/reference"))
    parser.add_argument("--repair-policy", default=DEFAULT_REPAIR_POLICY)
    parser.add_argument(
        "--archive-policy",
        action="append",
        dest="archive_policies",
        help=(
            "exact-data policy stored under --archive-root; repeat to merge policies. "
            "When omitted, the legacy source policy and --repair-policy are used."
        ),
    )
    parser.add_argument(
        "--database-policy",
        action="append",
        dest="database_policies",
        help=(
            "Already-imported exact-data policy to decode directly from the "
            "universe database; repeat to merge policies."
        ),
    )
    parser.add_argument("--aug4-cache", type=Path, default=Path("data/ml_model/ingestion_cache/2026-08-04/legacy-prefix.manifest.json"))
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trajectory-store", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    raise RuntimeError(
        "Historical reconstruction paused: physical-only reserve pricing is invalid for "
        "confirmed virtual-reserve pools. Implement and audit separate real/effective "
        "reserves, executable-liquidity limits, and causal event decoding before resuming. "
        "Raw downloads and live capture may continue; do not bypass this guard."
    )
    print(json.dumps({"phase": "worker_provenance",
                      "transaction_order_contract": TRANSACTION_ORDER_CONTRACT,
                      "source_sha256_at_import": MATERIALIZER_SOURCE_SHA256}), flush=True)
    if args.horizon_seconds <= 0:
        raise ValueError("horizon must be positive")
    policy_roots = {}
    for item in args.policy_archive_root:
        policy, separator, root = item.partition("=")
        if not policy or not separator or not root:
            raise ValueError("policy archive root must be POLICY=PATH")
        policy_roots[policy] = Path(root)
    bounds = day_window(args.date, "America/Toronto")
    candidates = load_candidates(args.candidate_manifest, bounds.start_epoch, bounds.end_epoch_exclusive)
    connection = sqlite3.connect(f"file:{args.universe_db.resolve()}?mode=ro", uri=True)
    reference = ReferenceBook.load(args.reference_root)
    database_policies = tuple(args.database_policies or ())
    archive_policies = tuple(
        args.archive_policies
        or ((args.repair_policy,) if database_policies else (SOURCE_POLICY, args.repair_policy))
    )
    verified_archive_windows: set[int] = set()
    swaps, pool_states = load_day_market_data(
        connection, args.archive_root, args.date, candidates, reference,
        archive_policies, args.aug4_cache, policy_roots, verified_archive_windows,
    )
    print(json.dumps({"phase": "archives_decoded", "date": args.date.isoformat(),
                      "mints": len(swaps), "verified_windows": len(verified_archive_windows)}), flush=True)
    if database_policies:
        reader = RawTransactionReader(tuple(args.spool_root or (DEFAULT_SPOOL,)))
        for seed_index, seed in enumerate(candidates):
            archive_coverage = load_coverage(
                connection, seed.mint, archive_policies,
                seed.trigger_epoch - 300, seed.trigger_epoch + args.horizon_seconds,
                verified_archive_windows=verified_archive_windows,
                database_completed_policies=(),
            )
            archive_coverage = CoverageLedger(
                [(interval.start_epoch, interval.end_epoch_exclusive) for interval in archive_coverage.exact], []
            )
            database_rows, database_states = load_mint_raw_market_data_from_database(
                connection, seed.mint, seed.pool, reference, database_policies, reader,
                start_epoch=seed.trigger_epoch - 300,
                end_epoch_exclusive=seed.trigger_epoch + args.horizon_seconds,
                already_decoded=archive_coverage,
            )
            by_signature = {
                row.event.signature: row for row in swaps.get(seed.mint, [])
            }
            for row in database_rows:
                by_signature.setdefault(row.event.signature, row)
            swaps[seed.mint] = sorted(by_signature.values(), key=lambda row: row.order_key)
            state_by_signature = {
                row.signature: row for row in pool_states.get(seed.mint, [])
            }
            for row in database_states:
                state_by_signature.setdefault(row.signature, row)
            pool_states[seed.mint] = sorted(
                state_by_signature.values(), key=lambda row: row.order_key
            )
            if (seed_index + 1) % 25 == 0:
                print(json.dumps({"phase": "database_context_decoded", "completed": seed_index + 1,
                                  "candidates": len(candidates)}), flush=True)
    results: list[dict[str, object]] = []
    store = TrajectoryStore(args.trajectory_store)
    stored: list[str] = []
    policies = archive_policies + database_policies
    for seed in candidates:
        end = seed.trigger_epoch + args.horizon_seconds
        try:
            coverage = load_coverage(
                connection,
                seed.mint,
                policies,
                seed.trigger_epoch - 300,
                end,
                known_zero_before_epoch=seed.migrated_epoch,
                verified_archive_windows=verified_archive_windows,
                database_completed_policies=database_policies,
            )
            trajectory, status = materialize_terminal_campaign(
                seed, swaps.get(seed.mint, []), coverage, connection,
                horizon_end_epoch=end,
                pool_states=pool_states.get(seed.mint, []),
            )
            status = {"mint": seed.mint, **status}
            if trajectory is not None:
                store.put(trajectory)
                stored.append(trajectory.campaign_id)
        except Exception as error:
            status = {"mint": seed.mint, "status": "rejected", "error": str(error)}
        results.append(status)
        if len(results) % 10 == 0:
            print(json.dumps({"phase": "materializing", "completed": len(results),
                              "candidates": len(candidates), "terminal": len(stored)}), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": "historical-rl-materialization-v2-verified-coverage",
        "transaction_order_contract": TRANSACTION_ORDER_CONTRACT,
        "source_sha256_at_import": MATERIALIZER_SOURCE_SHA256,
        "date": args.date.isoformat(),
        "candidate_manifest_sha256": hashlib.sha256(args.candidate_manifest.read_bytes()).hexdigest(),
        "archive_policies": list(archive_policies),
        "database_policies": list(database_policies),
        "policy_archive_roots": {key: str(value) for key, value in policy_roots.items()},
        "feature_schema_version": FeatureConfig().schema_version,
        "horizon_seconds": args.horizon_seconds,
        "candidates": len(candidates),
        "decoded_mints": len(swaps),
        "terminal_trajectories": len(stored),
        "stored_campaign_ids": stored,
        "results": results,
    }
    temporary = args.output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(args.output)
    connection.close()
    store.close()
    print(json.dumps({
        key: value for key, value in payload.items()
        if key not in {"results", "stored_campaign_ids"}
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
