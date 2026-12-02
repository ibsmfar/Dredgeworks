#!/usr/bin/env python3
"""Fast, fail-closed checkpoints for the external raw-page spool.

This module is intentionally not wired into the running v1 fetcher.  It is a
side-by-side implementation for the next planned handoff.

Clean restart trust model:

* page payload and page metadata are immutable and atomically committed;
* a durable checkpoint is committed only after page metadata;
* a run-level clean marker is committed only after every worker has drained;
* clean restart verifies checkpoint structure plus the final committed page;
* missing/unclean markers require the existing full page-by-page verifier.

The fast path is therefore never used after a crash, forced kill, missing
volume, or uncertain shutdown.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping


CHECKPOINT_VERSION = "external-spool-checkpoint-v2"
CHECKPOINT_FILE = "checkpoint.v2.json"
COMPLETE_FILE = "complete.v2.json"
CLEAN_SHUTDOWN_FILE = "clean-shutdown.v2.json"


def canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def durable_atomic_write(path: Path, payload: bytes) -> None:
    """Atomically replace *path* and request durability for file and directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        # Persist the rename where the filesystem supports directory fsync.
        try:
            descriptor = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError:
            # Some mounted filesystems (including some NTFS drivers) reject
            # directory fsync. The file itself is still durable; graceful
            # shutdown additionally performs an OS-level sync before unmount.
            pass
    finally:
        if temporary.exists():
            temporary.unlink()


def chain_digest(previous: str, page_meta: Mapping[str, Any]) -> str:
    digest = hashlib.sha256()
    digest.update(bytes.fromhex(previous))
    digest.update(canonical_json(page_meta))
    return digest.hexdigest()


def initial_chain_digest(
    window_id: int, base_ordinal: int, base_token: str | None
) -> str:
    return hashlib.sha256(
        canonical_json(
            {
                "version": CHECKPOINT_VERSION,
                "window_id": window_id,
                "base_ordinal": base_ordinal,
                "base_token": base_token,
            }
        )
    ).hexdigest()


@dataclass(frozen=True)
class WindowCheckpoint:
    version: str
    window_id: int
    base_ordinal: int
    base_token: str | None
    next_ordinal: int
    next_token: str | None
    transactions: int
    rolling_sha256: str
    last_meta_file: str | None
    last_data_file: str | None
    last_data_sha256: str | None
    complete: bool
    updated_at_ns: int

    @classmethod
    def empty(
        cls, window_id: int, base_ordinal: int, base_token: str | None
    ) -> "WindowCheckpoint":
        return cls(
            version=CHECKPOINT_VERSION,
            window_id=window_id,
            base_ordinal=base_ordinal,
            base_token=base_token,
            next_ordinal=base_ordinal,
            next_token=base_token,
            transactions=0,
            rolling_sha256=initial_chain_digest(window_id, base_ordinal, base_token),
            last_meta_file=None,
            last_data_file=None,
            last_data_sha256=None,
            complete=False,
            updated_at_ns=time.time_ns(),
        )


def checkpoint_path(directory: Path) -> Path:
    return directory / CHECKPOINT_FILE


def completion_path(directory: Path) -> Path:
    return directory / COMPLETE_FILE


def read_checkpoint(directory: Path) -> WindowCheckpoint | None:
    path = checkpoint_path(directory)
    if not path.exists():
        return None
    checkpoint = WindowCheckpoint(**json.loads(path.read_text()))
    if checkpoint.version != CHECKPOINT_VERSION:
        raise RuntimeError(f"unsupported checkpoint version: {path}")
    return checkpoint


def validate_checkpoint_identity(
    checkpoint: WindowCheckpoint,
    *,
    window_id: int,
    base_ordinal: int,
    base_token: str | None,
) -> None:
    if checkpoint.window_id != window_id:
        raise RuntimeError("checkpoint belongs to a different window")
    if checkpoint.base_ordinal != base_ordinal or checkpoint.base_token != base_token:
        raise RuntimeError("checkpoint base does not match imported SQLite prefix")
    if checkpoint.next_ordinal < checkpoint.base_ordinal:
        raise RuntimeError("checkpoint ordinal precedes its base")
    if len(checkpoint.rolling_sha256) != 64:
        raise RuntimeError("invalid checkpoint chain digest")


def page_identity(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Fields that define page ordering and immutable content."""
    return {
        "window_id": int(meta["window_id"]),
        "page_ordinal": int(meta["page_ordinal"]),
        "request_token": meta.get("request_token"),
        "response_token": meta.get("response_token"),
        "transactions_received": int(meta["transactions_received"]),
        "compressed_bytes": int(meta["compressed_bytes"]),
        "sha256": str(meta["sha256"]),
        "data_file": str(meta["data_file"]),
        "compression_codec": str(meta["compression_codec"]),
    }


def commit_page_checkpoint(
    directory: Path,
    *,
    window_id: int,
    base_ordinal: int,
    base_token: str | None,
    page_meta: Mapping[str, Any],
) -> WindowCheckpoint:
    """Durably advance a checkpoint after payload and metadata are committed."""
    identity = page_identity(page_meta)
    current = read_checkpoint(directory) or WindowCheckpoint.empty(
        window_id, base_ordinal, base_token
    )
    validate_checkpoint_identity(
        current,
        window_id=window_id,
        base_ordinal=base_ordinal,
        base_token=base_token,
    )
    ordinal = identity["page_ordinal"]
    if ordinal == current.next_ordinal - 1:
        # Retrying after an uncertain caller response is idempotent only when
        # it names the exact already-committed tail page.
        if (
            current.last_data_file == identity["data_file"]
            and current.last_data_sha256 == identity["sha256"]
            and current.next_token == identity["response_token"]
        ):
            return current
        raise RuntimeError("checkpoint retry conflicts with committed tail")
    if ordinal != current.next_ordinal:
        raise RuntimeError("checkpoint page ordinal is not contiguous")
    if identity["request_token"] != current.next_token:
        raise RuntimeError("checkpoint pagination token chain is broken")

    updated = WindowCheckpoint(
        version=CHECKPOINT_VERSION,
        window_id=window_id,
        base_ordinal=base_ordinal,
        base_token=base_token,
        next_ordinal=ordinal + 1,
        next_token=identity["response_token"],
        transactions=current.transactions + identity["transactions_received"],
        rolling_sha256=chain_digest(current.rolling_sha256, identity),
        last_meta_file=f"{ordinal:08d}.meta.json",
        last_data_file=identity["data_file"],
        last_data_sha256=identity["sha256"],
        complete=identity["response_token"] is None,
        updated_at_ns=time.time_ns(),
    )
    durable_atomic_write(checkpoint_path(directory), canonical_json(asdict(updated)))
    if updated.complete:
        durable_atomic_write(completion_path(directory), canonical_json(asdict(updated)))
    return updated


def verify_tail(directory: Path, checkpoint: WindowCheckpoint) -> None:
    if checkpoint.next_ordinal == checkpoint.base_ordinal:
        return
    if not checkpoint.last_meta_file or not checkpoint.last_data_file:
        raise RuntimeError("nonempty checkpoint has no tail files")
    meta_path = directory / checkpoint.last_meta_file
    data_path = directory / checkpoint.last_data_file
    meta = json.loads(meta_path.read_text())
    identity = page_identity(meta)
    if identity["window_id"] != checkpoint.window_id:
        raise RuntimeError("tail metadata belongs to another window")
    if identity["page_ordinal"] != checkpoint.next_ordinal - 1:
        raise RuntimeError("tail metadata ordinal does not match checkpoint")
    if identity["response_token"] != checkpoint.next_token:
        raise RuntimeError("tail token does not match checkpoint")
    compressed = data_path.read_bytes()
    if len(compressed) != identity["compressed_bytes"]:
        raise RuntimeError("tail payload size mismatch")
    digest = hashlib.sha256(compressed).hexdigest()
    if digest != identity["sha256"] or digest != checkpoint.last_data_sha256:
        raise RuntimeError("tail payload checksum mismatch")


def fast_resume(
    directory: Path,
    *,
    window_id: int,
    base_ordinal: int,
    base_token: str | None,
    clean_shutdown: bool,
) -> WindowCheckpoint:
    """Return a trusted fast checkpoint or require the caller's full audit."""
    if not clean_shutdown:
        raise RuntimeError("unclean shutdown requires full spool verification")
    checkpoint = read_checkpoint(directory)
    if checkpoint is None:
        raise RuntimeError("missing v2 checkpoint requires full spool verification")
    validate_checkpoint_identity(
        checkpoint,
        window_id=window_id,
        base_ordinal=base_ordinal,
        base_token=base_token,
    )
    verify_tail(directory, checkpoint)
    if checkpoint.complete:
        completed = WindowCheckpoint(
            **json.loads(completion_path(directory).read_text())
        )
        if completed != checkpoint:
            raise RuntimeError("completion marker disagrees with checkpoint")
    return checkpoint


def audit_checkpoint_chain(directory: Path, checkpoint: WindowCheckpoint) -> None:
    """Verify every page and the rolling digest before import/training."""
    token = checkpoint.base_token
    transactions = 0
    rolling = initial_chain_digest(
        checkpoint.window_id, checkpoint.base_ordinal, checkpoint.base_token
    )
    for ordinal in range(checkpoint.base_ordinal, checkpoint.next_ordinal):
        meta_path = directory / f"{ordinal:08d}.meta.json"
        meta = json.loads(meta_path.read_text())
        identity = page_identity(meta)
        if identity["window_id"] != checkpoint.window_id:
            raise RuntimeError("audit found page from another window")
        if identity["page_ordinal"] != ordinal:
            raise RuntimeError("audit found noncontiguous page ordinal")
        if identity["request_token"] != token:
            raise RuntimeError("audit found broken pagination token chain")
        data = (directory / identity["data_file"]).read_bytes()
        if len(data) != identity["compressed_bytes"]:
            raise RuntimeError("audit found payload size mismatch")
        if hashlib.sha256(data).hexdigest() != identity["sha256"]:
            raise RuntimeError("audit found payload checksum mismatch")
        rolling = chain_digest(rolling, identity)
        transactions += identity["transactions_received"]
        token = identity["response_token"]
    if token != checkpoint.next_token:
        raise RuntimeError("audit final token disagrees with checkpoint")
    if transactions != checkpoint.transactions:
        raise RuntimeError("audit transaction count disagrees with checkpoint")
    if rolling != checkpoint.rolling_sha256:
        raise RuntimeError("audit chain digest disagrees with checkpoint")
    if checkpoint.complete != (token is None):
        raise RuntimeError("audit completion state disagrees with checkpoint")


def commit_clean_shutdown(
    job_directory: Path,
    *,
    job_id: str,
    worker_states: Iterable[str],
) -> Path:
    states = tuple(worker_states)
    if not states or any(state != "drained" for state in states):
        raise RuntimeError("clean marker requires every worker to be drained")
    marker = {
        "version": CHECKPOINT_VERSION,
        "job_id": job_id,
        "workers": len(states),
        "state": "clean",
        "stopped_at_ns": time.time_ns(),
    }
    path = job_directory / CLEAN_SHUTDOWN_FILE
    durable_atomic_write(path, canonical_json(marker))
    return path


def clean_shutdown_is_valid(job_directory: Path, *, job_id: str) -> bool:
    path = job_directory / CLEAN_SHUTDOWN_FILE
    if not path.exists():
        return False
    try:
        marker = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return (
        marker.get("version") == CHECKPOINT_VERSION
        and marker.get("job_id") == job_id
        and marker.get("state") == "clean"
        and int(marker.get("workers") or 0) > 0
    )
