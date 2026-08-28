#!/usr/bin/env python3
"""Create a fail-closed, immutable daily archive of raw enrichment pages.

The command never deletes source data.  It validates the selected day, hashes
every raw page, writes a single compressed tar shard to the archive volume,
then verifies the completed shard from that volume.  A separate cleanup tool
may only act on a manifest whose status is ``archive_complete``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import zlib
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from spool_enrichment_pages import decode_page_bytes, load_meta, safe_policy
from decode_enrichment_windows import DECODER_VERSION, transaction_signature
import zstandard as zstd


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_SPOOL = Path("data/ml_universe/raw_page_spool")
DEFAULT_ARCHIVE_ROOT = Path("/Volumes/Seagate Backup Plus Drive/ML")
ARCHIVE_FORMAT_VERSION = "ml-raw-daily-v1"
MARKER_NAME = ".ml_archive_root.json"
UTC = timezone.utc


@dataclass(frozen=True)
class TargetWindow:
    id: int
    mint: str
    pool: str
    start_epoch: int
    end_epoch_exclusive: int
    decision_eligible_epoch: int
    selection_reason: str
    scan_status: str
    pages: int
    transactions_fetched: int
    decoded_swaps: int
    rpc_credits: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--spool-dir", type=Path, default=DEFAULT_SPOOL)
    parser.add_argument("--archive-root", type=Path, default=DEFAULT_ARCHIVE_ROOT)
    parser.add_argument(
        "--initialize-archive-root",
        action="store_true",
        help="create the archive identity marker after mount checks",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="write and fully verify the archive; source data is never deleted",
    )
    parser.add_argument(
        "--skip-existing-db-verifier",
        action="store_true",
        help="testing/debug only: do not invoke verify_enrichment_decode.py",
    )
    parser.add_argument(
        "--allow-local-archive-root",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args()


def day_bounds(value: date, timezone_name: str) -> tuple[int, int]:
    zone = ZoneInfo(timezone_name)
    start = datetime(value.year, value.month, value.day, tzinfo=zone)
    next_day = date.fromordinal(value.toordinal() + 1)
    end = datetime(next_day.year, next_day.month, next_day.day, tzinfo=zone)
    return int(start.timestamp()), int(end.timestamp())


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def ensure_archive_root(
    root: Path,
    *,
    initialize: bool,
    allow_local: bool,
) -> dict[str, Any]:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not allow_local:
        volumes = Path("/Volumes").resolve()
        if volumes not in root.parents:
            raise RuntimeError(f"archive root is not under /Volumes: {root}")
        if os.stat(root).st_dev == os.stat(volumes).st_dev:
            raise RuntimeError(
                "archive path is not a mounted external volume; refusing local fallback"
            )
    marker_path = root / MARKER_NAME
    if initialize:
        marker = {
            "archive_format": ARCHIVE_FORMAT_VERSION,
            "archive_id": hashlib.sha256(str(root).encode()).hexdigest()[:24],
            "created_at_utc": datetime.now(UTC).isoformat(),
            "resolved_root": str(root),
            "device": os.stat(root).st_dev,
        }
        atomic_json(marker_path, marker)
    if not marker_path.exists():
        raise RuntimeError(
            f"archive marker missing: {marker_path}; use --initialize-archive-root"
        )
    marker = json.loads(marker_path.read_text())
    if marker.get("archive_format") != ARCHIVE_FORMAT_VERSION:
        raise RuntimeError("wrong archive marker format")
    probe = root / f".write_probe.{os.getpid()}"
    probe.write_text("ok\n")
    probe.unlink()
    return marker


def load_target_windows(
    db_path: Path,
    policy: str,
    lower: int,
    upper: int,
) -> list[TargetWindow]:
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT w.id,w.mint,w.pool,w.start_epoch,w.end_epoch_exclusive,
               w.decision_eligible_epoch,w.selection_reason,
               COALESCE(s.status,'missing') AS scan_status,
               COALESCE(s.pages,0) AS pages,
               COALESCE(s.transactions_fetched,0) AS transactions_fetched,
               COALESCE(s.decoded_swaps,0) AS decoded_swaps,
               COALESCE(s.rpc_credits,0) AS rpc_credits
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
        ORDER BY w.id
        """,
        (policy, lower, upper),
    ).fetchall()
    conn.close()
    return [TargetWindow(**dict(row)) for row in rows]


def reproducibility_contract(repo_root: Path, db_path: Path) -> dict[str, Any]:
    scripts = [
        repo_root / "ml_pipeline/spool_enrichment_pages.py",
        repo_root / "ml_pipeline/decode_enrichment_windows.py",
        repo_root / "ml_pipeline/import_enrichment_spool.py",
    ]
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    schema = "\n".join(
        str(row[0]) for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name"
        )
    )
    conn.close()
    return {
        "decoder_version": DECODER_VERSION,
        "database_schema_sha256": hashlib.sha256(schema.encode()).hexdigest(),
        "code_sha256": {
            str(path.relative_to(repo_root)): sha256_file(path) for path in scripts
        },
        "reconstruction_note": (
            "Raw pages plus window metadata and these versioned decoder/import contracts "
            "are the immutable source from which normalized transactions can be rebuilt."
        ),
    }


def run_database_verifier(
    repo_root: Path,
    db_path: Path,
    spool_dir: Path,
    policy: str,
    day: date,
    timezone_name: str,
) -> dict[str, Any]:
    command = [
        str(repo_root / ".venv/bin/python"),
        str(repo_root / "ml_pipeline/verify_enrichment_decode.py"),
        "--ml-db", str(db_path),
        "--spool-dir", str(spool_dir),
        "--policy-version", policy,
        "--start-date", day.isoformat(),
        "--days", "1",
        "--timezone", timezone_name,
        "--verify-blobs", "none",
    ]
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(
            "database verifier failed:\n"
            + completed.stdout[-4000:]
            + completed.stderr[-4000:]
        )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("database verifier did not emit JSON") from exc


def inventory_spool(
    spool_dir: Path,
    policy: str,
    windows: Iterable[TargetWindow],
) -> tuple[list[dict[str, Any]], int, int, list[int], list[TargetWindow]]:
    safe = safe_policy(policy)
    inventory: list[dict[str, Any]] = []
    total_bytes = 0
    total_transactions = 0
    spooled_window_ids: list[int] = []
    inline_windows: list[TargetWindow] = []
    for window in windows:
        if window.scan_status != "complete":
            raise RuntimeError(
                f"window {window.id} is not complete: {window.scan_status}"
            )
        directory = spool_dir / safe / str(window.id)
        if not directory.is_dir():
            inline_windows.append(window)
            continue
        spooled_window_ids.append(window.id)
        meta_paths = sorted(directory.glob("*.meta.json"))
        if len(meta_paths) != window.pages:
            raise RuntimeError(
                f"window {window.id} page mismatch db={window.pages} disk={len(meta_paths)}"
            )
        transaction_count = 0
        expected_ordinal = 0
        expected_token: str | None = None
        for meta_path in meta_paths:
            meta = load_meta(meta_path)
            if meta.window_id != window.id or meta.page_ordinal != expected_ordinal:
                raise RuntimeError(f"invalid page identity: {meta_path}")
            if meta.request_token != expected_token:
                raise RuntimeError(f"broken pagination chain: {meta_path}")
            data_path = directory / meta.data_file
            if not data_path.is_file():
                raise RuntimeError(f"missing spool payload: {data_path}")
            data_hash = sha256_file(data_path)
            if data_hash != meta.sha256 or data_path.stat().st_size != meta.compressed_bytes:
                raise RuntimeError(f"spool payload checksum/size mismatch: {data_path}")
            # Decode every page once before it becomes eligible for local deletion.
            payload = decode_page_bytes(data_path.read_bytes(), meta.compression_codec)
            if len(payload.get("transactions") or []) != meta.transactions_received:
                raise RuntimeError(f"spool payload row mismatch: {data_path}")
            transaction_count += meta.transactions_received
            expected_token = meta.response_token
            expected_ordinal += 1
            for path, kind, digest in (
                (data_path, "page", data_hash),
                (meta_path, "page_metadata", sha256_file(meta_path)),
            ):
                relative = path.relative_to(spool_dir)
                size = path.stat().st_size
                inventory.append(
                    {"path": str(relative), "kind": kind, "bytes": size, "sha256": digest}
                )
                total_bytes += size
        if expected_token is not None:
            raise RuntimeError(f"window {window.id} did not exhaust pagination")
        if transaction_count != window.transactions_fetched:
            raise RuntimeError(
                f"window {window.id} tx mismatch db={window.transactions_fetched} "
                f"spool={transaction_count}"
            )
        total_transactions += transaction_count
    return inventory, total_bytes, total_transactions, spooled_window_ids, inline_windows


def export_inline_raw(
    db_path: Path,
    windows: list[TargetWindow],
    destination: Path,
) -> dict[str, Any] | None:
    if not windows:
        return None
    partial = destination.with_suffix(destination.suffix + ".partial")
    partial.unlink(missing_ok=True)
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    ids = [row.id for row in windows]
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"""
        SELECT m.window_id,t.signature,t.raw_codec,t.raw_blob
        FROM enrichment_window_transactions m
        JOIN exact_transactions t ON t.signature=m.signature
        WHERE m.window_id IN ({placeholders})
        ORDER BY m.window_id,t.block_time,t.slot,t.transaction_index,t.signature
        """,
        ids,
    )
    count = 0
    with partial.open("wb") as raw_output:
        compressor = zstd.ZstdCompressor(level=6, threads=-1)
        with compressor.stream_writer(raw_output, closefd=False) as output:
            for row in rows:
                if row["raw_codec"] != "zlib-json-v1":
                    raise RuntimeError(
                        f"missing spool window contains non-inline raw row: {row['signature']}"
                    )
                transaction = json.loads(zlib.decompress(row["raw_blob"]))
                if transaction_signature(transaction) != row["signature"]:
                    raise RuntimeError(f"inline raw signature mismatch: {row['signature']}")
                record = {
                    "window_id": int(row["window_id"]),
                    "signature": str(row["signature"]),
                    "transaction": transaction,
                }
                output.write(json.dumps(record, separators=(",", ":")).encode() + b"\n")
                count += 1
        raw_output.flush()
        os.fsync(raw_output.fileno())
    conn.close()
    expected = sum(row.transactions_fetched for row in windows)
    if count != expected:
        raise RuntimeError(f"inline transaction mismatch expected={expected} actual={count}")
    os.replace(partial, destination)
    return {
        "archive_file": destination.name,
        "archive_bytes": destination.stat().st_size,
        "archive_sha256": sha256_file(destination),
        "transactions": count,
        "windows": ids,
    }


def verify_inline_raw(path: Path, expected_transactions: int) -> None:
    count = 0
    with path.open("rb") as raw_input:
        with zstd.ZstdDecompressor().stream_reader(raw_input) as reader:
            text_buffer = b""
            while chunk := reader.read(8 * 1024 * 1024):
                text_buffer += chunk
                lines = text_buffer.split(b"\n")
                text_buffer = lines.pop()
                for line in lines:
                    record = json.loads(line)
                    if transaction_signature(record["transaction"]) != record["signature"]:
                        raise RuntimeError("inline archive signature verification failed")
                    count += 1
            if text_buffer:
                record = json.loads(text_buffer)
                if transaction_signature(record["transaction"]) != record["signature"]:
                    raise RuntimeError("inline archive signature verification failed")
                count += 1
    if count != expected_transactions:
        raise RuntimeError(
            f"inline archive count mismatch expected={expected_transactions} actual={count}"
        )


def create_tar_zstd(
    spool_dir: Path,
    policy: str,
    window_ids: list[int],
    destination: Path,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".partial")
    partial.unlink(missing_ok=True)
    safe = safe_policy(policy)
    with tempfile.NamedTemporaryFile("w", delete=False) as list_file:
        list_path = Path(list_file.name)
        for window_id in window_ids:
            list_file.write(f"{safe}/{window_id}\n")
    try:
        env = dict(os.environ)
        env["COPYFILE_DISABLE"] = "1"
        with partial.open("wb") as output:
            tar = subprocess.Popen(
                ["tar", "-cf", "-", "-T", str(list_path)],
                cwd=spool_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert tar.stdout is not None
            zstd = subprocess.Popen(
                ["zstd", "-T0", "-3", "-q", "-c"],
                stdin=tar.stdout,
                stdout=output,
                stderr=subprocess.PIPE,
            )
            tar.stdout.close()
            zstd_stderr = zstd.communicate()[1]
            tar_stderr = tar.communicate()[1]
            if tar.returncode != 0 or zstd.returncode != 0:
                raise RuntimeError(
                    f"archive pipeline failed tar={tar.returncode} zstd={zstd.returncode}\n"
                    + tar_stderr.decode(errors="replace")
                    + zstd_stderr.decode(errors="replace")
                )
            output.flush()
            os.fsync(output.fileno())
        os.replace(partial, destination)
    finally:
        list_path.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)


def verify_archive(archive_path: Path, expected_files: int) -> dict[str, Any]:
    subprocess.run(["zstd", "-q", "-t", str(archive_path)], check=True)
    zstd = subprocess.Popen(["zstd", "-q", "-d", "-c", str(archive_path)], stdout=subprocess.PIPE)
    assert zstd.stdout is not None
    listing = subprocess.run(
        ["tar", "-tf", "-"],
        stdin=zstd.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    zstd.stdout.close()
    zstd_return = zstd.wait()
    if zstd_return != 0 or listing.returncode != 0:
        raise RuntimeError("archive decompression/listing verification failed")
    members = [line for line in listing.stdout.splitlines() if line and not line.endswith("/")]
    if len(members) != expected_files:
        raise RuntimeError(
            f"archive file count mismatch expected={expected_files} actual={len(members)}"
        )
    return {
        "archive_bytes": archive_path.stat().st_size,
        "archive_sha256": sha256_file(archive_path),
        "archive_files": len(members),
        "zstd_test": "ok",
        "tar_listing": "ok",
    }


def main() -> int:
    args = parse_args()
    repo_root = Path(__file__).resolve().parent.parent
    db_path = args.ml_db.resolve()
    spool_dir = args.spool_dir.resolve()
    archive_root = args.archive_root.resolve()
    marker = ensure_archive_root(
        archive_root,
        initialize=args.initialize_archive_root,
        allow_local=args.allow_local_archive_root,
    )
    lower, upper = day_bounds(args.date, args.timezone)
    windows = load_target_windows(db_path, args.policy_version, lower, upper)
    if not windows:
        raise RuntimeError("no target windows")
    if not args.skip_existing_db_verifier:
        verifier = run_database_verifier(
            repo_root,
            db_path,
            spool_dir,
            args.policy_version,
            args.date,
            args.timezone,
        )
    else:
        verifier = {"skipped": True}

    preview = {
        "format_version": ARCHIVE_FORMAT_VERSION,
        "status": "validated_source" if not args.execute else "archiving",
        "day": args.date.isoformat(),
        "timezone": args.timezone,
        "day_start_epoch": lower,
        "day_end_epoch_exclusive": upper,
        "policy_version": args.policy_version,
        "source_db": str(db_path),
        "source_spool": str(spool_dir),
        "archive_root": str(archive_root),
        "archive_id": marker["archive_id"],
        "reproducibility": reproducibility_contract(repo_root, db_path),
        "window_count": len(windows),
        "db_transactions": sum(row.transactions_fetched for row in windows),
        "db_rpc_credits": sum(row.rpc_credits for row in windows),
        "source_verifier": verifier,
        "source_data_deleted": False,
        "deletion_eligible": False,
    }
    if not args.execute:
        print(json.dumps(preview, indent=2, sort_keys=True))
        return 0

    inventory, source_bytes, spool_transactions, spooled_ids, inline_windows = inventory_spool(
        spool_dir, args.policy_version, windows
    )
    day_dir = archive_root / "raw" / args.date.isoformat()
    day_dir.mkdir(parents=True, exist_ok=True)
    archive_path = day_dir / f"{safe_policy(args.policy_version)}.raw-pages.tar.zst"
    inline_path = day_dir / f"{safe_policy(args.policy_version)}.inline-raw.ndjson.zst"
    manifest_path = day_dir / f"{safe_policy(args.policy_version)}.manifest.json"
    if archive_path.exists() or inline_path.exists() or manifest_path.exists():
        raise RuntimeError(
            f"archive already exists; refusing overwrite: {archive_path}"
        )
    free_bytes = shutil.disk_usage(archive_root).free
    if free_bytes < source_bytes + 10 * 1024**3:
        raise RuntimeError(
            f"insufficient archive headroom free={free_bytes} source={source_bytes}"
        )
    create_tar_zstd(
        spool_dir,
        args.policy_version,
        spooled_ids,
        archive_path,
    )
    archive_verification = verify_archive(archive_path, len(inventory))
    inline_verification = export_inline_raw(db_path, inline_windows, inline_path)
    inline_transactions = 0
    if inline_verification is not None:
        inline_transactions = int(inline_verification["transactions"])
        verify_inline_raw(inline_path, inline_transactions)
        inline_verification["zstd_and_content_test"] = "ok"
    transactions = spool_transactions + inline_transactions
    if transactions != preview["db_transactions"]:
        raise RuntimeError(
            f"aggregate transaction reconciliation failed db={preview['db_transactions']} "
            f"archive={transactions}"
        )
    manifest = {
        **preview,
        "status": "archive_complete",
        "completed_at_utc": datetime.now(UTC).isoformat(),
        "source_spool_bytes": source_bytes,
        "source_file_count": len(inventory),
        "transactions": transactions,
        "spool_transactions": spool_transactions,
        "inline_transactions": inline_transactions,
        "archive_file": archive_path.name,
        "archive_verification": archive_verification,
        "inline_archive_verification": inline_verification,
        "archive_bytes_total": archive_verification["archive_bytes"]
        + (inline_verification["archive_bytes"] if inline_verification else 0),
        "windows": [asdict(row) for row in windows],
        "files": inventory,
        "deletion_eligible": True,
        "deletion_note": "report only; this command contains no deletion implementation",
    }
    atomic_json(manifest_path, manifest)
    # Read the final manifest from the external volume and recheck its identity.
    persisted = json.loads(manifest_path.read_text())
    if persisted.get("status") != "archive_complete" or not persisted.get("deletion_eligible"):
        raise RuntimeError("persisted manifest verification failed")
    print(json.dumps({
        "status": persisted["status"],
        "day": persisted["day"],
        "windows": persisted["window_count"],
        "transactions": persisted["transactions"],
        "source_spool_bytes": persisted["source_spool_bytes"],
        "archive_bytes": persisted["archive_bytes_total"],
        "archive_sha256": persisted["archive_verification"]["archive_sha256"],
        "manifest": str(manifest_path),
        "source_data_deleted": False,
        "deletion_eligible": True,
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
