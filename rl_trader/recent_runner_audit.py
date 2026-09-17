from __future__ import annotations

import argparse
import json
import sqlite3
import ssl
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from backfill_daily import day_window


DEXSCREENER_TOKENS = "https://api.dexscreener.com/tokens/v1/solana/{}"
GECKO_OHLCV = "https://api.geckoterminal.com/api/v2/networks/solana/pools/{}/ohlcv/minute"


@dataclass(frozen=True)
class Graduate:
    mint: str
    pool: str
    migrated_epoch: int
    total_supply: float
    maximum_5m_transactions: int
    lifetime_transactions: int


def request_json(url: str, *, attempts: int = 5) -> Any:
    error: Exception | None = None
    macos_ca = Path("/etc/ssl/cert.pem")
    tls = ssl.create_default_context(cafile=str(macos_ca) if macos_ca.exists() else None)
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/json;version=20230302",
                    "User-Agent": "kill-trenches-runner-audit/1",
                },
            )
            with urllib.request.urlopen(request, timeout=30, context=tls) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}")
                return json.loads(response.read())
        except Exception as exc:
            error = exc
            if attempt + 1 < attempts:
                time.sleep(min(16.0, 2.0**attempt))
    raise RuntimeError(f"request failed after {attempts} attempts: {error}")


def chunks(values: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


def load_graduates(connection: sqlite3.Connection, start: date, end: date) -> list[Graduate]:
    lower = day_window(start, "America/Toronto").start_epoch
    upper = day_window(end, "America/Toronto").end_epoch_exclusive
    rows = connection.execute(
        """
        SELECT g.mint,g.pool,g.migrated_epoch,
               COALESCE(f.total_supply,1000000000.0),
               COALESCE(MAX(b.transaction_count),0),
               COALESCE(SUM(b.transaction_count),0)
        FROM graduated_mints g
        LEFT JOIN bundle_fingerprints f ON f.mint=g.mint
        LEFT JOIN pool_activity_buckets b ON b.mint=g.mint AND b.bucket_seconds=300
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
        GROUP BY g.mint,g.pool,g.migrated_epoch,f.total_supply
        ORDER BY g.migrated_epoch,g.mint
        """,
        (lower, upper),
    ).fetchall()
    return [Graduate(str(row[0]), str(row[1]), int(row[2]), float(row[3]), int(row[4]), int(row[5])) for row in rows]


def dex_snapshot(graduates: Sequence[Graduate]) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    by_mint: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, str]] = []
    pool_by_mint = {row.mint: row.pool for row in graduates}
    for batch in chunks([row.mint for row in graduates], 30):
        url = DEXSCREENER_TOKENS.format(",".join(batch))
        try:
            payload = request_json(url)
            if not isinstance(payload, list):
                raise RuntimeError("response is not a pair list")
            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for pair in payload:
                mint = str((pair.get("baseToken") or {}).get("address") or "")
                if mint in pool_by_mint:
                    grouped[mint].append(pair)
            for mint, pairs in grouped.items():
                expected = pool_by_mint[mint]
                chosen = next(
                    (pair for pair in pairs if str(pair.get("pairAddress")) == expected),
                    max(pairs, key=lambda pair: float((pair.get("liquidity") or {}).get("usd") or 0)),
                )
                by_mint[mint] = chosen
        except Exception as error:
            failures.append({"mints": ",".join(batch), "error": str(error)})
        time.sleep(0.22)
    return by_mint, failures


def selected_leads(
    graduates: Sequence[Graduate],
    dex: dict[str, dict[str, Any]],
    jupiter: dict[str, dict[str, float]],
    *,
    top_activity_per_day: int,
) -> list[Graduate]:
    by_day: dict[str, list[Graduate]] = defaultdict(list)
    for row in graduates:
        local_day = datetime.fromtimestamp(row.migrated_epoch, timezone.utc).astimezone(
            ZoneInfo("America/Toronto")
        ).date().isoformat()
        by_day[local_day].append(row)
    chosen: dict[str, Graduate] = {}
    for rows in by_day.values():
        for row in sorted(rows, key=lambda item: (-item.maximum_5m_transactions, item.mint))[:top_activity_per_day]:
            chosen[row.mint] = row
    for row in graduates:
        pair = dex.get(row.mint) or {}
        mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
        changes = pair.get("priceChange") or {}
        maximum_change = max((float(value or 0) for value in changes.values()), default=0.0)
        if mcap >= 1_000_000.0 or maximum_change >= 100.0:
            chosen[row.mint] = row
        if float((jupiter.get(row.mint) or {}).get("maximum_mcap_usd", 0.0)) >= 1_000_000.0:
            chosen[row.mint] = row
    return sorted(chosen.values(), key=lambda item: (item.migrated_epoch, item.mint))


def load_jupiter_snapshots(path: Path | None, wanted: set[str]) -> dict[str, dict[str, float]]:
    if path is None or not path.is_file():
        return {}
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    rows = connection.execute(
        "SELECT mint,MAX(mcap_usd),MAX(buy_volume_5m_usd+sell_volume_5m_usd) "
        "FROM rl_gate_snapshots WHERE source='jupiter_toptrending_5m' GROUP BY mint"
    ).fetchall()
    connection.close()
    return {
        str(mint): {
            "maximum_mcap_usd": float(mcap),
            "maximum_total_volume_5m_usd": float(volume),
        }
        for mint, mcap, volume in rows
        if str(mint) in wanted
    }


def gecko_path(row: Graduate) -> dict[str, Any]:
    before = row.migrated_epoch + 24 * 60 * 60
    query = urllib.parse.urlencode({
        "aggregate": 5,
        "before_timestamp": before,
        "limit": 300,
        "currency": "usd",
        "token": "base",
    })
    payload = request_json(f"{GECKO_OHLCV.format(row.pool)}?{query}")
    candles = (((payload or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    normalized = sorted(
        [
            {
                "epoch": int(value[0]),
                "open_usd": float(value[1]),
                "high_usd": float(value[2]),
                "low_usd": float(value[3]),
                "close_usd": float(value[4]),
                "volume_usd": float(value[5]),
            }
            for value in candles
            if isinstance(value, list) and len(value) >= 6 and int(value[0]) >= row.migrated_epoch
        ],
        key=lambda value: value["epoch"],
    )
    peak = max((value["high_usd"] for value in normalized), default=0.0) * row.total_supply
    first = next(
        (value for value in normalized if value["high_usd"] * row.total_supply >= 120_000.0),
        None,
    )
    first_mcap = float(first["open_usd"] * row.total_supply) if first else None
    serious_audit_lead = bool(
        first_mcap and peak >= 1_000_000.0 and peak >= 2.0 * first_mcap
    )
    return {
        "mint": row.mint,
        "pool": row.pool,
        "migrated_epoch": row.migrated_epoch,
        "maximum_5m_transactions": row.maximum_5m_transactions,
        "lifetime_transactions": row.lifetime_transactions,
        "candles": len(normalized),
        "first_120k_candle_epoch": first["epoch"] if first else None,
        "first_120k_candle_open_mcap_usd": first_mcap,
        "peak_24h_mcap_usd": peak or None,
        "serious_runner_audit_lead": serious_audit_lead,
        "path": normalized,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cross-source audit of recent Pump.fun runner leads")
    parser.add_argument("--db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--end-date", type=date.fromisoformat, required=True)
    parser.add_argument("--top-activity-per-day", type=int, default=20)
    parser.add_argument("--collector-db", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    connection = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    graduates = load_graduates(connection, args.start_date, args.end_date)
    connection.close()
    jupiter = load_jupiter_snapshots(args.collector_db, {row.mint for row in graduates})
    dex, dex_failures = dex_snapshot(graduates)
    leads = selected_leads(
        graduates, dex, jupiter, top_activity_per_day=args.top_activity_per_day
    )
    paths: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for index, row in enumerate(leads, 1):
        try:
            paths.append(gecko_path(row))
        except Exception as error:
            failures.append({"mint": row.mint, "pool": row.pool, "error": str(error)})
        print(json.dumps({"phase": "gecko", "complete": index, "total": len(leads)}), flush=True)
        time.sleep(2.1)
    payload = {
        "version": "recent-runner-cross-source-audit-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "start_date": args.start_date.isoformat(),
        "end_date": args.end_date.isoformat(),
        "selection": (
            "outcome-blind top Helius five-minute activity per graduation day, union current "
            "Dexscreener survivor/mover leads; GeckoTerminal supplies launch-day OHLCV audit only"
        ),
        "training_use": "audit-only; never use this selected subset to estimate natural runner prevalence",
        "sources": {
            "helius": "local graduated-mint and coarse pool-activity database",
            "dexscreener": "https://api.dexscreener.com/tokens/v1/solana/{tokenAddresses}",
            "geckoterminal": "https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/minute",
            "jupiter": "local causal snapshots from Jupiter toptrending/5m",
        },
        "graduates": len(graduates),
        "dex_pairs": len(dex),
        "jupiter_recent_graduates": len(jupiter),
        "leads": len(leads),
        "serious_runner_audit_leads": sum(bool(row["serious_runner_audit_lead"]) for row in paths),
        "paths": paths,
        "dex_failures": dex_failures,
        "gecko_failures": failures,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        key: value for key, value in payload.items()
        if key not in {"paths", "dex_failures", "gecko_failures"}
    }, sort_keys=True))
    return 0 if not dex_failures and not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
