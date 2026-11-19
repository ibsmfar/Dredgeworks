#!/usr/bin/env python3
"""Build an auditable two-day Emerald swap-feature EDA dataset.

The external HSP3 archives are read-only. Output is a resumable SQLite database
plus JSON/Markdown summaries under alpha/generated. One archive part commits at
a time. Stored payloads are transaction-level balance projections, so a decoded
row is explicitly a net transaction swap, not an instruction-level swap.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np

ALPHA = Path(__file__).resolve().parent
REPO = ALPHA.parent.parent
ML_PIPELINE = REPO / "ml_pipeline"
if str(ML_PIPELINE) not in sys.path:
    sys.path.insert(0, str(ML_PIPELINE))

from core.readers.manifests import validate_existing  # noqa: E402
from core.readers.day_reader import iter_archived_pages  # noqa: E402
from decode_enrichment_windows import (  # noqa: E402
    WSOL_MINT,
    account_keys,
    decode_swap_with_reason,
    normalize_quote_mint,
    transaction_signature,
)

VERSION = "alpha-feature-eda-v1"
DEFAULT_DATES = ("2026-08-04", "2026-08-05")
FEATURES = (
    "direction_buy",
    "sol_amount",
    "price_change_simple",
    "elapsed_seconds",
    "quote_reserve_sol",
    "age_seconds",
    "cumulative_volume_sol",
    "return_since_start",
    "drawdown_from_high",
    "initial_cohort_supply_share",
    "current_cohort_holdings_share",
)
PERCENTILES = (0.01, 0.05, 0.25, 0.50, 0.75, 0.95, 0.99, 0.999)


@dataclass(frozen=True)
class Window:
    id: int
    policy_version: str
    mint: str
    pool: str
    quote_mint: str
    graduation_epoch: int
    start_epoch: int
    end_epoch_exclusive: int


def atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.replace(temp, path)


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def load_selected_parts(parts_path: Path, dates: tuple[str, ...]) -> list[dict[str, Any]]:
    payload = json.loads(parts_path.read_text())
    rows = [row for row in payload["parts"] if row["cohort_local_date"] in dates]
    rows.sort(key=lambda row: (row["cohort_local_date"], row["part"]))
    found = {row["cohort_local_date"] for row in rows}
    if found != set(dates):
        raise RuntimeError(f"missing selected cohort parts: {set(dates) - found}")
    return rows


def load_windows(db_path: Path, policies: list[str]) -> dict[str, dict[int, Window]]:
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    result: dict[str, dict[int, Window]] = {}
    for policy in policies:
        rows = conn.execute(
            """
            SELECT w.id,w.policy_version,w.mint,w.pool,
                   COALESCE(g.quote_mint,?) quote_mint,g.migrated_epoch graduation_epoch,
                   w.start_epoch,w.end_epoch_exclusive
            FROM enrichment_windows w JOIN graduated_mints g ON g.mint=w.mint
            WHERE w.policy_version=? ORDER BY w.id
            """,
            (WSOL_MINT, policy),
        ).fetchall()
        result[policy] = {int(row["id"]): Window(**dict(row)) for row in rows}
    conn.close()
    return result


def verify_inventory(
    parts: list[dict[str, Any]], archive_root: Path, windows: dict[str, dict[int, Window]]
) -> dict[str, Any]:
    by_day: dict[str, Counter] = defaultdict(Counter)
    manifests = []
    for part in parts:
        policy = part["policy_version"]
        day = part["cohort_local_date"]
        manifest = validate_existing(archive_root, policy, date.fromisoformat(day), deep=False)
        if int(manifest["windows"]) != int(part["windows"]):
            raise RuntimeError(f"window count mismatch for {policy}")
        if len(windows.get(policy, {})) != int(part["windows"]):
            raise RuntimeError(f"universe DB window count mismatch for {policy}")
        shard = archive_root / policy / day / str(manifest["shard"]["file"])
        manifests.append({
            "policy_version": policy,
            "day": day,
            "mints": int(part["distinct_mints"]),
            "windows": int(manifest["windows"]),
            "pages": int(manifest["pages"]),
            "transactions": int(manifest["transactions"]),
            "shard_bytes": int(manifest["shard"]["bytes"]),
            "shard_sha256": str(manifest["shard"]["sha256"]),
            "shard_path": str(shard),
        })
        by_day[day].update(
            mints=int(part["distinct_mints"]), parts=1, windows=int(manifest["windows"]),
            pages=int(manifest["pages"]), transactions=int(manifest["transactions"]),
            shard_bytes=int(manifest["shard"]["bytes"]),
        )
    return {
        "version": VERSION,
        "selection_record": str(ALPHA / "COHORT_SELECTION.md"),
        "archive_root": str(archive_root),
        "days": {day: dict(values) for day, values in sorted(by_day.items())},
        "parts": manifests,
    }


def connect_output(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=FILE")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS processed_parts(
          policy_version TEXT PRIMARY KEY, day TEXT NOT NULL, pages INTEGER NOT NULL,
          transactions INTEGER NOT NULL, decoded_rows INTEGER NOT NULL,
          completed_at_utc TEXT NOT NULL, counters_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS base_swaps(
          id INTEGER PRIMARY KEY, day TEXT NOT NULL, mint TEXT NOT NULL, pool TEXT NOT NULL,
          signature TEXT NOT NULL, block_time INTEGER NOT NULL, slot INTEGER NOT NULL,
          transaction_index INTEGER, source_event_index INTEGER NOT NULL DEFAULT 0,
          side TEXT NOT NULL, direction_buy INTEGER NOT NULL,
          sol_amount REAL NOT NULL, execution_price_sol REAL NOT NULL,
          pool_price_sol REAL, observed_price_sol REAL NOT NULL,
          quote_reserve_sol REAL, graduation_epoch INTEGER NOT NULL,
          source_policy TEXT NOT NULL, source_page INTEGER NOT NULL,
          source_projection TEXT NOT NULL,
          decimal_audit_ok INTEGER NOT NULL, quality_flags TEXT NOT NULL,
          UNIQUE(mint,signature)
        );
        CREATE INDEX IF NOT EXISTS base_swaps_order ON base_swaps(mint,slot,transaction_index,signature);
        CREATE INDEX IF NOT EXISTS base_swaps_day ON base_swaps(day);
        CREATE TABLE IF NOT EXISTS swaps(
          id INTEGER PRIMARY KEY, day TEXT NOT NULL, mint TEXT NOT NULL, pool TEXT NOT NULL,
          signature TEXT NOT NULL, block_time INTEGER NOT NULL, slot INTEGER NOT NULL,
          transaction_index INTEGER, source_event_index INTEGER NOT NULL,
          side TEXT NOT NULL, direction_buy INTEGER NOT NULL,
          sol_amount REAL NOT NULL, execution_price_sol REAL NOT NULL,
          pool_price_sol REAL, observed_price_sol REAL NOT NULL,
          price_change_simple REAL, elapsed_seconds REAL, quote_reserve_sol REAL,
          age_seconds REAL NOT NULL, cumulative_volume_sol REAL NOT NULL,
          return_since_start REAL, drawdown_from_high REAL,
          initial_cohort_supply_share REAL, current_cohort_holdings_share REAL,
          order_status TEXT NOT NULL, price_status TEXT NOT NULL,
          reserve_status TEXT NOT NULL, cohort_status TEXT NOT NULL,
          source_projection TEXT NOT NULL, quality_flags TEXT NOT NULL,
          UNIQUE(mint,signature)
        );
        CREATE INDEX IF NOT EXISTS swaps_day_feature ON swaps(day,mint);
        """
    )
    return conn


def decimal_audit(transaction: dict[str, Any], mints: set[str]) -> tuple[bool, int]:
    checked = 0
    for field in ("preTokenBalances", "postTokenBalances"):
        for row in transaction.get("meta", {}).get(field) or []:
            if row.get("mint") not in mints:
                continue
            token = row.get("uiTokenAmount") or {}
            raw, decimals, text = token.get("amount"), token.get("decimals"), token.get("uiAmountString")
            if raw is None or decimals is None or text is None:
                continue
            checked += 1
            try:
                expected = int(raw) / (10 ** int(decimals))
                if not math.isclose(float(text), expected, rel_tol=1e-12, abs_tol=1e-12):
                    return False, checked
            except (TypeError, ValueError, OverflowError):
                return False, checked
    return True, checked


def decode_parts(
    conn: sqlite3.Connection, parts: list[dict[str, Any]], archive_root: Path,
    windows: dict[str, dict[int, Window]], status_path: Path,
) -> dict[str, Any]:
    total = Counter()
    completed = {row[0] for row in conn.execute("SELECT policy_version FROM processed_parts")}
    for part_index, part in enumerate(parts, 1):
        policy, day = part["policy_version"], part["cohort_local_date"]
        if policy in completed:
            continue
        part_counts = Counter()
        window_map = windows[policy]
        expected_page: dict[int, int] = defaultdict(int)
        expected_token: dict[int, str | None] = defaultdict(lambda: None)
        terminal: set[int] = set()
        insert_rows = []
        for archived in iter_archived_pages(archive_root, policy, date.fromisoformat(day)):
            header = archived.header
            window_id = int(header["window_id"])
            window = window_map.get(window_id)
            if window is None:
                raise RuntimeError(f"unplanned window {window_id} in {policy}")
            ordinal = int(header["page_ordinal"])
            if ordinal != expected_page[window_id] or header.get("request_token") != expected_token[window_id]:
                raise RuntimeError(f"pagination chain mismatch {policy} window={window_id}")
            order_keys = []
            page_signatures: set[str] = set()
            for tx in archived.transactions:
                part_counts["transactions"] += 1
                signature = transaction_signature(tx)
                if not signature or tx.get("blockTime") is None:
                    part_counts["invalid_identity"] += 1
                    continue
                signature = str(signature)
                if signature in page_signatures:
                    part_counts["duplicate_signature_in_page"] += 1
                    continue
                page_signatures.add(signature)
                bt = int(tx["blockTime"])
                if not window.start_epoch <= bt < window.end_epoch_exclusive:
                    raise RuntimeError(f"transaction outside requested interval: {signature}")
                txi = int(tx["transactionIndex"]) if tx.get("transactionIndex") is not None else None
                slot = int(tx.get("slot") or 0)
                order_keys.append((bt, slot, -1 if txi is None else txi))
                if window.pool not in account_keys(tx):
                    part_counts["pool_not_referenced"] += 1
                    continue
                quote_mint = normalize_quote_mint(window.quote_mint)
                if quote_mint != WSOL_MINT:
                    part_counts["non_sol_quote_unavailable"] += 1
                    continue
                swap, reason = decode_swap_with_reason(tx, window.mint, window.pool, quote_mint)
                part_counts[f"decode_{reason}"] += 1
                if swap is None:
                    continue
                observed = swap.pool_price_quote or swap.execution_price_quote
                if not math.isfinite(observed) or observed <= 0:
                    part_counts["invalid_price"] += 1
                    continue
                audit_ok, audit_checked = decimal_audit(tx, {window.mint, WSOL_MINT})
                part_counts["decimal_entries_checked"] += audit_checked
                if not audit_ok:
                    part_counts["decimal_audit_failed_swaps"] += 1
                    continue
                flags = ["transaction_net_aggregate", "multi_swap_instruction_order_unavailable"]
                if txi is None:
                    flags.append("transaction_index_missing")
                if swap.pool_price_quote is None:
                    flags.append("pool_price_missing_used_execution_price")
                if swap.pool_quote_reserve < 0 or not math.isfinite(swap.pool_quote_reserve):
                    reserve = None
                    flags.append("quote_reserve_invalid")
                else:
                    reserve = float(swap.pool_quote_reserve)
                insert_rows.append((
                    day, window.mint, window.pool, signature, bt, slot, txi, 0,
                    swap.side, 1 if swap.side == "buy" else 0, float(swap.quote_amount),
                    float(swap.execution_price_quote),
                    float(swap.pool_price_quote) if swap.pool_price_quote is not None else None,
                    float(observed), reserve, window.graduation_epoch, policy, ordinal,
                    "swap-decoder-input-v1", 1, ",".join(flags),
                ))
                if len(insert_rows) >= 10_000:
                    before = conn.total_changes
                    conn.executemany(
                        """INSERT OR IGNORE INTO base_swaps(
                        day,mint,pool,signature,block_time,slot,transaction_index,source_event_index,
                        side,direction_buy,sol_amount,execution_price_sol,pool_price_sol,
                        observed_price_sol,quote_reserve_sol,graduation_epoch,source_policy,
                        source_page,source_projection,decimal_audit_ok,quality_flags)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", insert_rows,
                    )
                    part_counts["decoded_inserted"] += conn.total_changes - before
                    part_counts["deduplicated"] += len(insert_rows) - (conn.total_changes - before)
                    insert_rows.clear()
            if order_keys != sorted(order_keys):
                part_counts["pages_noncausal_transport_order"] += 1
            expected_page[window_id] += 1
            expected_token[window_id] = header.get("response_token")
            if header.get("response_token") is None:
                terminal.add(window_id)
            part_counts["pages"] += 1
        if insert_rows:
            before = conn.total_changes
            conn.executemany(
                """INSERT OR IGNORE INTO base_swaps(
                day,mint,pool,signature,block_time,slot,transaction_index,source_event_index,
                side,direction_buy,sol_amount,execution_price_sol,pool_price_sol,
                observed_price_sol,quote_reserve_sol,graduation_epoch,source_policy,
                source_page,source_projection,decimal_audit_ok,quality_flags)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", insert_rows,
            )
            part_counts["decoded_inserted"] += conn.total_changes - before
            part_counts["deduplicated"] += len(insert_rows) - (conn.total_changes - before)
        if terminal != set(window_map):
            raise RuntimeError(f"incomplete windows in {policy}: {sorted(set(window_map)-terminal)[:10]}")
        conn.execute(
            "INSERT INTO processed_parts VALUES(?,?,?,?,?,?,?)",
            (policy, day, part_counts["pages"], part_counts["transactions"],
             part_counts["decoded_inserted"], datetime.now(timezone.utc).isoformat(),
             json.dumps(dict(part_counts), sort_keys=True)),
        )
        conn.commit()
        total.update(part_counts)
        atomic_json(status_path, {
            "version": VERSION, "status": "decoding", "completed_parts": part_index,
            "total_parts": len(parts), "last_completed_policy": policy,
            "counters_this_invocation": dict(total),
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        print(json.dumps({"phase": "decode", "part": part_index, "policy": policy, **dict(part_counts)}), flush=True)
    return dict(total)


def materialize_features(conn: sqlite3.Connection, status_path: Path) -> dict[str, int]:
    existing = conn.execute("SELECT COUNT(*) FROM swaps").fetchone()[0]
    base = conn.execute("SELECT COUNT(*) FROM base_swaps").fetchone()[0]
    if existing == base and base > 0:
        return {"base_swaps": base, "feature_rows": existing, "resumed_complete": 1}
    if existing:
        conn.execute("DELETE FROM swaps")
        conn.commit()
    mints = [row[0] for row in conn.execute("SELECT DISTINCT mint FROM base_swaps ORDER BY mint")]
    counters = Counter(base_swaps=base, mints=len(mints))
    insert_sql = """INSERT INTO swaps VALUES(
      ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
    for mint_number, mint in enumerate(mints, 1):
        rows = conn.execute(
            """SELECT id,day,mint,pool,signature,block_time,slot,transaction_index,
            source_event_index,side,direction_buy,sol_amount,execution_price_sol,pool_price_sol,
            observed_price_sol,quote_reserve_sol,graduation_epoch,source_projection,quality_flags
            FROM base_swaps WHERE mint=?
            ORDER BY slot, CASE WHEN transaction_index IS NULL THEN 1 ELSE 0 END,
                     transaction_index, signature""", (mint,),
        ).fetchall()
        slot_counts = Counter(int(row[6]) for row in rows)
        slot_missing = Counter(int(row[6]) for row in rows if row[7] is None)
        cumulative = 0.0
        first_price: float | None = None
        first_price_permanently_unknown = False
        high: float | None = None
        previous_price: float | None = None
        previous_time: int | None = None
        previous_order_known = True
        out = []
        for row in rows:
            (row_id, day, row_mint, pool, signature, bt, slot, txi, event_index, side,
             direction, sol_amount, execution, pool_price, price, reserve, graduation,
             projection, base_flags) = row
            unresolved = txi is None and slot_counts[int(slot)] > 1
            order_status = "unresolved_same_slot_missing_transaction_index" if unresolved else "resolved"
            if unresolved:
                counters["unresolved_order_rows"] += 1
            cumulative += float(sol_amount)
            age = float(bt - graduation)
            elapsed = None if unresolved or previous_time is None else float(bt - previous_time)
            price_change = None
            if not unresolved and previous_price is not None and previous_order_known:
                price_change = float(price) / previous_price - 1.0
            if first_price is None and not first_price_permanently_unknown:
                if unresolved:
                    first_price_permanently_unknown = True
                else:
                    first_price = float(price)
            if unresolved:
                return_start = None
                drawdown = None
            else:
                return_start = None if first_price is None else float(price) / first_price - 1.0
                candidate_high = max(high or float(price), float(price))
                drawdown = float(price) / candidate_high - 1.0
            high = max(high or float(price), float(price))
            flags = base_flags + (",order_sensitive_values_unavailable" if unresolved else "")
            reserve_status = "valid" if reserve is not None else "invalid"
            out.append((
                row_id, day, row_mint, pool, signature, bt, slot, txi, event_index, side,
                direction, sol_amount, execution, pool_price, price, price_change, elapsed,
                reserve, age, cumulative, return_start, drawdown, None, None, order_status,
                "valid_no_dust_cutoff", reserve_status,
                "unavailable_no_faithful_pregraduation_or_historical_balance_source",
                projection, flags,
            ))
            previous_time = int(bt)
            if unresolved:
                previous_price = None
                previous_order_known = False
            else:
                previous_price = float(price)
                previous_order_known = True
        conn.executemany(insert_sql, out)
        counters["feature_rows"] += len(out)
        if mint_number % 100 == 0:
            conn.commit()
            atomic_json(status_path, {
                "version": VERSION, "status": "features", "mints_complete": mint_number,
                "mints_total": len(mints), "feature_rows": counters["feature_rows"],
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            })
    conn.commit()
    return dict(counters)


def weighted_quantiles(values: np.ndarray, weights: np.ndarray, qs: Iterable[float]) -> list[float]:
    order = np.argsort(values, kind="stable")
    values, weights = values[order], weights[order]
    cumulative = np.cumsum(weights)
    # Inverse empirical CDF: first observed value whose cumulative weight reaches q.
    targets = np.asarray(tuple(qs)) * cumulative[-1]
    indices = np.searchsorted(cumulative, targets, side="left")
    return [float(values[min(int(index), len(values)-1)]) for index in indices]


def feature_summary(conn: sqlite3.Connection, feature: str, day: str | None) -> dict[str, Any]:
    where = " WHERE day=?" if day else ""
    params = (day,) if day else ()
    total = int(conn.execute(f"SELECT COUNT(*) FROM swaps{where}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT {feature},mint FROM swaps{where} AND {feature} IS NOT NULL" if day else
        f"SELECT {feature},mint FROM swaps WHERE {feature} IS NOT NULL", params,
    ).fetchall()
    if not rows:
        unavailable = total if feature in {"initial_cohort_supply_share", "current_cohort_holdings_share"} else 0
        return {"total_rows": total, "valid": 0, "missing": total-unavailable,
                "invalid": 0, "unavailable": unavailable, "zero": 0,
                "swap_weighted": None, "coin_balanced": None}
    values = np.fromiter((float(row[0]) for row in rows), dtype=np.float64, count=len(rows))
    mints = [str(row[1]) for row in rows]
    counts = Counter(mints)
    weights = np.fromiter((1.0 / counts[mint] for mint in mints), dtype=np.float64, count=len(rows))
    exact = np.quantile(values, PERCENTILES, method="inverted_cdf")
    names = ["p1", "p5", "p25", "p50", "p75", "p95", "p99", "p99_9"]
    base = {"min": float(values.min()), "max": float(values.max())}
    swap = {**base, **dict(zip(names, (float(v) for v in exact)))}
    balanced_values = weighted_quantiles(values, weights, PERCENTILES)
    balanced = {**base, **dict(zip(names, balanced_values))}
    return {"total_rows": total, "valid": len(rows), "missing": total-len(rows),
            "invalid": 0, "unavailable": 0, "zero": int(np.count_nonzero(values == 0)),
            "swap_weighted": swap, "coin_balanced": balanced}


def build_summary(conn: sqlite3.Connection, inventory: dict[str, Any]) -> dict[str, Any]:
    days = sorted(inventory["days"])
    summaries = {"pooled": {}, **{day: {} for day in days}}
    for scope in summaries:
        day = None if scope == "pooled" else scope
        for feature in FEATURES:
            summaries[scope][feature] = feature_summary(conn, feature, day)
    swap_counts = [int(row[0]) for row in conn.execute("SELECT COUNT(*) FROM swaps GROUP BY mint")]
    count_values = np.asarray(swap_counts, dtype=np.float64)
    busiest = conn.execute(
        "SELECT mint,day,COUNT(*) n FROM swaps GROUP BY mint ORDER BY n DESC,mint LIMIT 20"
    ).fetchall()
    total_swaps = int(count_values.sum()) if len(count_values) else 0
    concentration = {}
    for fraction in (0.001, 0.01, 0.05, 0.10):
        n = max(1, math.ceil(len(swap_counts) * fraction))
        concentration[f"top_{fraction:g}_coin_fraction"] = {
            "coins": n, "swap_share": float(sum(sorted(swap_counts, reverse=True)[:n]) / total_swaps)
        }
    tail_examples = {}
    for feature in ("sol_amount", "price_change_simple", "elapsed_seconds", "quote_reserve_sol",
                    "return_since_start", "drawdown_from_high"):
        tail_examples[feature] = [dict(zip(
            ("day","mint","signature","slot","transaction_index",feature,"quality_flags"), row
        )) for row in conn.execute(
            f"SELECT day,mint,signature,slot,transaction_index,{feature},quality_flags "
            f"FROM swaps WHERE {feature} IS NOT NULL ORDER BY ABS({feature}) DESC LIMIT 10"
        )]
    quality = {row[0]: int(row[1]) for row in conn.execute(
        "SELECT order_status,COUNT(*) FROM swaps GROUP BY order_status"
    )}
    decode = {row[0]: json.loads(row[1]) for row in conn.execute(
        "SELECT policy_version,counters_json FROM processed_parts ORDER BY policy_version"
    )}
    return {
        "version": VERSION, "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "inventory": inventory,
        "policies": {
            "observation": "one net balance-delta swap per transaction; instructions unavailable",
            "price": "positive finite post-event pool reserve ratio; execution price fallback; no dust cutoff or clipping",
            "return": "simple return current/previous-1 and current/first-1",
            "ordering": "slot then transactionIndex; order-sensitive values null for same-slot rows lacking transactionIndex",
            "percentiles": "exact inverse empirical CDF; coin-balanced rows weighted 1/(valid rows for coin)",
        },
        "feature_summaries": summaries,
        "swaps_per_coin": {
            "coins": len(swap_counts), "total_swaps": total_swaps,
            "min": int(count_values.min()), "max": int(count_values.max()),
            **dict(zip(("p1","p5","p25","p50","p75","p95","p99","p99_9"),
                       (float(v) for v in np.quantile(count_values, PERCENTILES, method="inverted_cdf")))),
            "busiest": [dict(zip(("mint","day","swaps"), row)) for row in busiest],
            "concentration": concentration,
        },
        "quality": quality, "decode_counters_by_part": decode, "tail_examples": tail_examples,
    }


def fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.8g}"
    return str(value)


def write_report(path: Path, summary: dict[str, Any]) -> None:
    inv = summary["inventory"]["days"]
    spc = summary["swaps_per_coin"]
    lines = [
        "# Alpha two-day feature EDA", "",
        "**Scope.** Provisional training-only cohorts 2026-08-04 and 2026-08-05 "
        "(America/Toronto), selected before outcome inspection. Every frozen coin and its available "
        "continuous first-up-to-12-hour stored primary-pool history is included. Later dates are untouched.", "",
        "## Provenance and processed totals", "",
        "| Graduation day | Mints | Parts | Archive transactions | Decoded swap rows |", "|---|---:|---:|---:|---:|",
    ]
    for day, values in inv.items():
        decoded = summary["feature_summaries"][day]["sol_amount"]["valid"]
        lines.append(f"| {day} | {values['mints']:,} | {values['parts']} | {values['transactions']:,} | {decoded:,} |")
    lines += ["", f"Pooled: {spc['coins']:,} coins with decoded swaps and {spc['total_swaps']:,} decoded rows. "
              "Raw archives were read and validated in place; no acquisition or raw mutation occurred.", "",
              "A decoded row is a **transaction-net balance-delta swap**, not necessarily one instruction. "
              "The Emerald projection omits instructions and logs, so multiple swaps within one transaction "
              "cannot be separated or ordered. Every row carries this source limitation.", "",
              "## Feature definitions and validity", "",
              "Direction is buy=1/sell=0. SOL amount is the absolute WSOL pool-leg change. Price uses the "
              "positive post-event pool reserve ratio, falling back to transaction execution price only when "
              "the pool ratio is unavailable. Price changes and tracked returns are simple returns. No dust "
              "threshold, clipping, USD conversion, future maximum, or end-of-coin normalization is used. "
              "Elapsed time uses actual block timestamps; no inactivity rows are invented. Cumulative volume "
              "counts buys and sells positively. Drawdown uses only the observed high through that row.", "",
              "Initial-cohort supply share and current cohort holdings share are unavailable for every row. "
              "The local projection starts at graduation and lacks instructions/arbitrary transfer history; it "
              "also cannot provide point-in-time historical holder balances. These are null with an explicit "
              "unavailable status, not zero.", "", "## Pooled percentiles", "",
              "Swap-weighted percentiles give every decoded row equal weight. Coin-balanced percentiles give "
              "each coin total weight one (each valid row gets weight 1/n for that coin). Both use the exact "
              "inverse empirical CDF; no sampling or quantile approximation is used.", ""]
    header = "| Feature | Valid | Missing/unavailable | Min | p1 | p5 | p25 | p50 | p75 | p95 | p99 | p99.9 | Max |"
    lines += [header, "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for feature in FEATURES:
        row = summary["feature_summaries"]["pooled"][feature]
        values = row["swap_weighted"] or {}
        lines.append("| " + " | ".join([
            feature, f"{row['valid']:,}", f"{row['missing'] + row['unavailable']:,}",
            *[fmt(values.get(key)) for key in ("min","p1","p5","p25","p50","p75","p95","p99","p99_9","max")]
        ]) + " |")
    lines += ["", "The machine-readable summary contains the same table by day and coin-balanced, plus exact "
              "zero/missing counts and concrete tail transactions.", "", "## Activity concentration", "",
              f"Swaps per coin range from {spc['min']:,} to {spc['max']:,}; median {fmt(spc['p50'])}, "
              f"p95 {fmt(spc['p95'])}, p99 {fmt(spc['p99'])}. The busiest 1% of decoded coins contribute "
              f"{100*spc['concentration']['top_0.01_coin_fraction']['swap_share']:.2f}% of rows.", "",
              "## Scaling implications", "",
              "SOL amount, elapsed time, quote reserve, age, and cumulative volume are nonnegative and "
              "heavy-tailed candidates for `log1p` before a later training-only scaler. Direction stays binary. "
              "Signed price change, return-since-start, and drawdown need separate robust treatment; `log1p` "
              "is not valid across their full signed ranges. Cohort shares cannot be scaled until a faithful "
              "historical source exists. This run does not fit a scaler.", "",
              "## Limitations and next decision", "",
              "This is a rough two-day diagnostic, not evidence of predictive edge and not a final scaling "
              "specification. Inspect the recorded tail examples before setting any validity threshold. Decide "
              "whether transaction-net observations are acceptable or whether a richer instruction-preserving "
              "source is required. Separately decide whether cohort enrichment is worth acquiring; do not fill "
              "those missing fields with current balances or zeros. No classifier was trained, so accuracy, F1, "
              "and confusion matrices are inapplicable.", ""]
    path.write_text("\n".join(lines))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, default=Path("/Volumes/Seagate Backup Plus Drive/ML/raw_day_shards"))
    parser.add_argument("--universe-db", type=Path, default=REPO / "data/ml_universe/universe.sqlite")
    parser.add_argument("--parts", type=Path, default=REPO / "acquisition_sprint_20260907/continuous_first12h/parts.json")
    parser.add_argument("--output-dir", type=Path, default=ALPHA / "generated/two_day_feature_eda")
    parser.add_argument("--dates", nargs="+", default=list(DEFAULT_DATES))
    parser.add_argument("--inventory-only", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    # Shared archive helpers take the ML directory and append raw_day_shards.
    # Accept the user-facing raw_day_shards path as well.
    archive_root = args.archive_root.parent if args.archive_root.name == "raw_day_shards" else args.archive_root
    dates = tuple(args.dates)
    parts = load_selected_parts(args.parts, dates)
    windows = load_windows(args.universe_db, [row["policy_version"] for row in parts])
    inventory = verify_inventory(parts, archive_root, windows)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    atomic_json(args.output_dir / "inventory.json", inventory)
    if args.inventory_only:
        print(json.dumps(inventory, indent=2))
        return 0
    status_path = args.output_dir / "status.json"
    atomic_json(status_path, {"version": VERSION, "status": "starting", "dates": dates,
                              "updated_at_utc": datetime.now(timezone.utc).isoformat()})
    conn = connect_output(args.output_dir / "swaps.sqlite")
    decode_counts = decode_parts(conn, parts, archive_root, windows, status_path)
    feature_counts = materialize_features(conn, status_path)
    summary = build_summary(conn, inventory)
    atomic_json(args.output_dir / "summary.json", summary)
    write_report(ALPHA / "TWO_DAY_FEATURE_EDA_REPORT.md", summary)
    final = {"version": VERSION, "status": "complete", "dates": dates,
             "decode_counts_this_invocation": decode_counts, "feature_counts": feature_counts,
             "summary": str(args.output_dir / "summary.json"),
             "database": str(args.output_dir / "swaps.sqlite"),
             "completed_at_utc": datetime.now(timezone.utc).isoformat()}
    atomic_json(status_path, final)
    conn.close()
    print(json.dumps(final, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
