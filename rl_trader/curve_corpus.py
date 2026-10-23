"""Build an isolated, training-blocked observed-price or curve corpus."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3

from core.readers.source import iter_day_pages
from core.readers.manifests import manifest_path
from backfill_daily import day_window
from decode_enrichment_windows import normalize_quote_mint, transaction_signature, WSOL_MINT
from materialize_trajectory_v2 import USD_STABLECOIN_MINTS

from .curve_decode import decode_curve_transaction
from .curve_materialize import CURVE_CONTRACT, OrderedCurve, materialize_curve_campaign
from .historical_materialize import (
    SOURCE_POLICY, RawTransactionReader, ReferenceBook, CoverageLedger,
    _source_options, _bundle_timeline, archive_window_identity,
    load_candidates, load_coverage, transaction_order_index,
)
from .trajectory import TrajectoryStore
from .observed_materialize import materialize_observed_campaign

_ROOT = Path(__file__).resolve().parent.parent
_FILES = ["rl_trader/" + name for name in ("curve_corpus.py", "curve_materialize.py", "curve_decode.py",
    "pumpswap_events.py", "historical_materialize.py", "features.py", "execution.py", "contracts.py", "trajectory.py", "config.py")]
_FILES += ["ml_pipeline/decode_enrichment_windows.py", "ml_pipeline/archive_training_source.py"]
_FILES += ["rl_trader/observed_materialize.py"]
_FILES += ["core/decoding/pumpswap.py", "core/util/base58.py",
           "core/prices/reference_market.py"]
_FILES += ['core/readers/__init__.py', 'core/readers/day_reader.py', 'core/readers/hsp3.py', 'core/readers/manifests.py', 'core/readers/retained.py', 'core/readers/source.py', 'core/readers/spool_pages.py', 'core/readers/transactions.py']
SOURCE_HASHES = {name: hashlib.sha256((_ROOT / name).read_bytes()).hexdigest() for name in _FILES}


def decode_ordered(raw: dict, mint: str, pool: str, quote_mint: str,
                   reference: ReferenceBook, database_index: int = -1, *,
                   retain_unpriced_flow: bool = False) -> OrderedCurve | None:
    if (raw.get("meta") or {}).get("err") is not None:
        return None
    epoch = raw.get("blockTime")
    if epoch is None:
        raise ValueError("transaction lacks block time")
    quote_mint = normalize_quote_mint(quote_mint)
    if quote_mint == WSOL_MINT:
        conversion = reference.usd(int(epoch))
    elif quote_mint in USD_STABLECOIN_MINTS:
        conversion = 1.0
    else:
        raise ValueError(f"unsupported quote mint: {quote_mint}")
    tx = decode_curve_transaction(raw, mint, pool, quote_mint, conversion,
                                  retain_unpriced_flow=retain_unpriced_flow)
    return None if tx is None else OrderedCurve(tx, transaction_order_index(raw, database_index), conversion)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--archive-root", type=Path, default=Path("/Volumes/Seagate Backup Plus Drive/ML"))
    parser.add_argument("--archive-policy", action="append", default=[])
    parser.add_argument("--policy-archive-root", action="append", default=[])
    parser.add_argument("--database-policy", action="append", default=[])
    parser.add_argument("--spool-root", type=Path, action="append")
    parser.add_argument("--aug4-cache", type=Path, default=Path("data/ml_model/ingestion_cache/2026-08-04/legacy-prefix.manifest.json"))
    parser.add_argument("--reference-root", type=Path, default=Path("data/ml_model/daily/reference"))
    parser.add_argument("--candidate-manifest", type=Path, required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--horizon-seconds", type=int, default=3600)
    parser.add_argument("--limit", type=int, help="First N manifest candidates; never ranked by outcome")
    parser.add_argument("--representation", choices=("curve", "observed", "observed-clean"), default="curve")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trajectory-store", type=Path, required=True)
    args = parser.parse_args()
    observed = args.representation != "curve"
    clean = args.representation == "observed-clean"
    contract = ("observed-swap-price-flow-v2" if clean else
                "observed-swap-price-flow-v1" if observed else CURVE_CONTRACT)
    # Guard before scanning archives: never append new semantics to an old store.
    existing_hold = args.trajectory_store / "TRAINING_BLOCKED.json"
    if existing_hold.exists() and json.loads(existing_hold.read_text()).get("contract") != contract:
        raise ValueError("representation differs from existing corpus; use a new output store")
    if (args.trajectory_store / "index.sqlite").exists() and not existing_hold.exists():
        raise ValueError("refusing to write an admitted corpus; use a new output store")
    if args.horizon_seconds <= 0 or (args.limit is not None and args.limit <= 0):
        parser.error("horizon and optional limit must be positive")
    if not args.archive_policy and not args.database_policy:
        parser.error("at least one source policy is required")
    roots = {}
    for item in args.policy_archive_root:
        policy, separator, root = item.partition("=")
        if not policy or not separator or not root:
            parser.error("policy root must be POLICY=PATH")
        roots[policy] = Path(root)
    # Reject known incompatible containers before hashing/reading gigabytes.
    for policy in args.archive_policy:
        path = manifest_path(roots.get(policy, args.archive_root), policy, args.date)
        if path.is_file() and json.loads(path.read_text()).get("payload_projection") == "swap-decoder-input-v1":
            raise ValueError(f"compact archive lacks curve events; full-source repair required: {path}")
    bounds = day_window(args.date, "America/Toronto")
    candidates = load_candidates(args.candidate_manifest, bounds.start_epoch, bounds.end_epoch_exclusive)
    if args.limit:
        candidates = candidates[:args.limit]
    seeds = {seed.mint: seed for seed in candidates}
    if len(seeds) != len(candidates):
        raise ValueError("candidate manifest has duplicate mints")
    connection = sqlite3.connect(f"file:{args.universe_db.resolve()}?mode=ro", uri=True)
    reference = ReferenceBook.load(args.reference_root)
    reader = RawTransactionReader(tuple(args.spool_root)) if args.spool_root else RawTransactionReader()
    rows = defaultdict(list)
    errors = defaultdict(list)
    seen = defaultdict(set)
    verified = set()
    counters = Counter()

    def consume(raw, mint, pool, quote, database_index=-1):
        sig = transaction_signature(raw)
        if not sig:
            errors[mint].append({"error": "missing transaction signature"})
            return
        # Overlapping source windows contain identical transactions. Decode
        # duplicates too and let resolve_tape reject semantic conflicts.
        try:
            row = decode_ordered(raw, mint, pool, quote, reference, database_index,
                                 retain_unpriced_flow=clean)
            if row is not None:
                rows[mint].append(row)
            seen[mint].add(sig)
            counters["raw_transactions_read"] += 1
        except (ValueError, RuntimeError) as error:
            if not errors[mint]:
                print(json.dumps({"phase": "first_decode_error", "mint": mint,
                                  "signature": sig, "error": str(error)}), flush=True)
            if len(errors[mint]) < 10:
                errors[mint].append({"signature": sig, "error": str(error)})
            counters["decode_errors"] += 1

    for policy in args.archive_policy:
        root = roots.get(policy, args.archive_root)
        kwargs = {}
        if policy == SOURCE_POLICY:
            snapshot, cache = _source_options(root, args.date, args.aug4_cache)
            kwargs = {"legacy_snapshot": snapshot, "legacy_cache_manifest": cache}
        identities = {}
        for page in iter_day_pages(archive_root=root, policy=policy, process_date=args.date, **kwargs):
            verified.add(page.window_id)
            if page.window_id not in identities:
                identities[page.window_id] = archive_window_identity(connection, page.window_id, policy)
            mint, pool, quote = identities[page.window_id]
            if mint not in seeds:
                continue
            if pool != seeds[mint].pool:
                raise ValueError("candidate pool differs from source window pool")
            for raw in page.transactions:
                epoch = raw.get("blockTime")
                if epoch is None or seeds[mint].migrated_epoch <= epoch < seeds[mint].trigger_epoch + args.horizon_seconds:
                    consume(raw, mint, pool, quote)
            counters["selected_pages"] += 1
            if counters["selected_pages"] % 100 == 0:
                print(json.dumps({"phase": "archive_decode", **counters}), flush=True)
        print(json.dumps({"phase": "archive_complete", "policy": policy, **counters}), flush=True)

    results = []
    args.trajectory_store.mkdir(parents=True, exist_ok=True)
    hold = args.trajectory_store / "TRAINING_BLOCKED.json"
    if not hold.exists():
        hold.write_text(json.dumps({
            "reason": ("observed-price construction requires structural and coverage audit" if observed
                       else "virtual-curve reconstruction pilot requires independent audit"),
            "contract": contract,
        }, indent=2) + "\n")
    store = TrajectoryStore(args.trajectory_store)
    for seed in candidates:
        end = seed.trigger_epoch + args.horizon_seconds
        if args.database_policy:
            db_coverage = load_coverage(connection, seed.mint, args.database_policy,
                seed.migrated_epoch, end, database_completed_policies=args.database_policy)
            # Only exact completed intervals, not coarse empty buckets, prove
            # that retained database payloads belong to these source policies.
            exact = CoverageLedger([(i.start_epoch, i.end_epoch_exclusive) for i in db_coverage.exact], [])
            quote_row = connection.execute("SELECT quote_mint FROM graduated_mints WHERE mint=?", (seed.mint,)).fetchone()
            for codec, blob, index, epoch, sig in connection.execute(
                "SELECT raw_codec,raw_blob,transaction_index,block_time,signature FROM exact_transactions "
                "WHERE mint=? AND pool=? AND block_time>=? AND block_time<? "
                "ORDER BY block_time,slot,transaction_index,signature",
                (seed.mint, seed.pool, seed.migrated_epoch, end)):
                if sig in seen[seed.mint] or not exact.complete(epoch, epoch + 1):
                    continue
                try:
                    raw = reader.read(codec, bytes(blob), sig)
                    consume(raw, seed.mint, seed.pool, quote_row[0] or WSOL_MINT, int(index))
                except (ValueError, RuntimeError, FileNotFoundError) as error:
                    if len(errors[seed.mint]) < 10:
                        errors[seed.mint].append({"signature": sig, "error": str(error)})
        try:
            if errors[seed.mint]:
                status = {"status": "source_decode_repair_required", "errors": errors[seed.mint]}
            else:
                coverage = load_coverage(connection, seed.mint, args.archive_policy + args.database_policy,
                    seed.migrated_epoch - 300, end, known_zero_before_epoch=seed.migrated_epoch,
                    verified_archive_windows=verified, database_completed_policies=args.database_policy)
                materialize = materialize_observed_campaign if observed else materialize_curve_campaign
                trajectory, status = materialize(seed, rows[seed.mint], coverage,
                    _bundle_timeline(connection, seed.mint), horizon_end_epoch=end,
                    **({"price_quality": clean} if observed else {}))
                if trajectory is not None:
                    store.put(trajectory)
                    status["campaign_id"] = trajectory.campaign_id
        except (ValueError, RuntimeError) as error:
            status = {"status": "rejected", "error": str(error)}
        results.append({"mint": seed.mint, "decoded_curve_transactions": len(rows[seed.mint]), **status})
        print(json.dumps({"phase": "candidate", "completed": len(results), **results[-1]}), flush=True)
    payload = {"contract": contract,
        "price_quality_policy": {"minimum_price_mark_trade_usd": .01,
                                 "retain_all_flow": True} if clean else None,
        "representation": args.representation, "date": args.date.isoformat(), "training_ready": False,
        "source_sha256_at_import": SOURCE_HASHES,
        "candidate_manifest_sha256": hashlib.sha256(args.candidate_manifest.read_bytes()).hexdigest(),
        "archive_policies": args.archive_policy, "database_policies": args.database_policy,
        "policy_archive_roots": {key: str(value) for key, value in roots.items()},
        "horizon_seconds": args.horizon_seconds, "selection": "manifest_order_prefix" if args.limit else "all_manifest_candidates",
        "candidates": len(candidates), "counts": dict(Counter(row["status"] for row in results)),
        "decode_counters": dict(counters), "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(args.output)
    store.close()
    connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
