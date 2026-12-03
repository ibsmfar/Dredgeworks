from __future__ import annotations

import sqlite3
from pathlib import Path


def connect_read_only(path: Path) -> sqlite3.Connection:
    """Open the collector database without allowing the analysis layer to mutate it."""
    absolute = path.expanduser().resolve()
    connection = sqlite3.connect(f"file:{absolute}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def collection_sessions(
    connection: sqlite3.Connection, gap_seconds: int = 30
) -> list[tuple[int, int]]:
    """Return contiguous collector sessions in local-observation milliseconds."""
    rows = connection.execute("SELECT observed_at_ms FROM raw_transactions ORDER BY observed_at_ms")
    sessions: list[tuple[int, int]] = []
    start: int | None = None
    previous: int | None = None
    max_gap_ms = gap_seconds * 1000
    for row in rows:
        observed = int(row[0])
        if start is None:
            start = observed
        elif previous is not None and observed - previous > max_gap_ms:
            sessions.append((start, previous))
            start = observed
        previous = observed
    if start is not None and previous is not None:
        sessions.append((start, previous))
    return sessions


def session_end_for(observed_at_ms: int, sessions: list[tuple[int, int]]) -> int:
    for start, end in sessions:
        if start <= observed_at_ms <= end:
            return end
    return observed_at_ms
