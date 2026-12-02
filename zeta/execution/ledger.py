"""Durable compact operational snapshot plus immutable completed-order history."""

import json, sqlite3, fcntl, time
from pathlib import Path


def load_state(db):
    row = db.execute("select data from snapshot where id=1").fetchone()
    if not row:
        return None
    state = json.loads(row[0])
    if state.get("history_storage") == "tables_v1":
        for field, table in [
            ("positions", "position_history"),
            ("attempts", "attempt_history"),
        ]:
            state[field].update(
                (key, json.loads(data))
                for key, data in db.execute("select id,data from " + table)
            )
        state["seen_signals"].update(db.execute("select id,at from signal_history"))
    return state


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = open(str(path) + ".lock", "a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise RuntimeError("Another engine owns this ledger") from None
        self.db = sqlite3.connect(path)
        self.db.execute("pragma journal_mode=WAL")
        self.db.execute("pragma synchronous=FULL")
        self.db.executescript("""CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at REAL NOT NULL,kind TEXT NOT NULL,data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS position_history(id TEXT PRIMARY KEY,data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attempt_history(id TEXT PRIMARY KEY,data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS signal_history(id TEXT PRIMARY KEY,at REAL NOT NULL);""")
        self.metrics = {"commits": 0, "total_seconds": 0.0, "max_seconds": 0.0}
        self.archived = {
            table: {r[0] for r in self.db.execute("select id from " + table)}
            for table in ("position_history", "attempt_history", "signal_history")
        }

    def load(self):
        return load_state(self.db)

    def commit(self, state, kind, details):
        started = time.perf_counter()
        self._commit(state, kind, details)
        duration = time.perf_counter() - started
        self.metrics["commits"] += 1
        self.metrics["total_seconds"] += duration
        self.metrics["max_seconds"] = max(self.metrics["max_seconds"], duration)

    def _commit(self, state, kind, details):
        if kind in (
            "worker_started",
            "build_completed",
            "dispatch_latency",
            "prepared_refresh_error",
            "order_error",
            "feed_error",
            "exit_feed_error",
            "runtime_health",
        ):
            with self.db:
                self.db.execute(
                    "insert into events(at,kind,data) values(?,?,?)",
                    (time.time(), kind, json.dumps(details, allow_nan=False)),
                )
            return
        # Preserve every completed record, but never serialize its bytes again on
        # routine events. All history inserts and current order intent are atomic.
        positions = {
            k: v
            for k, v in state["positions"].items()
            if v["state"] in ("CLOSED", "BUY_FAILED")
        }
        attempts = {k: v for k, v in state["attempts"].items() if v["resolved"]}
        new = {
            table: [
                (k, json.dumps(v, allow_nan=False))
                for k, v in values.items()
                if k not in self.archived[table]
            ]
            for table, values in [
                ("position_history", positions),
                ("attempt_history", attempts),
            ]
        }
        new["signal_history"] = [
            (k, v)
            for k, v in state["seen_signals"].items()
            if k not in self.archived["signal_history"]
        ]
        compact = {
            **state,
            "history_storage": "tables_v1",
            "positions": {
                k: v for k, v in state["positions"].items() if k not in positions
            },
            "attempts": {
                k: v for k, v in state["attempts"].items() if k not in attempts
            },
            "seen_signals": {},
        }
        with self.db:
            for table, rows in new.items():
                self.db.executemany("insert into " + table + " values(?,?)", rows)
            self.db.execute(
                "insert into snapshot values(1,?) on conflict(id) do update set data=excluded.data",
                (json.dumps(compact, allow_nan=False),),
            )
            self.db.execute(
                "insert into events(at,kind,data) values(?,?,?)",
                (time.time(), kind, json.dumps(details, allow_nan=False)),
            )
        for table, rows in new.items():
            self.archived[table].update(k for k, v in rows)

    def close(self):
        self.db.close()
        self.lock.close()
