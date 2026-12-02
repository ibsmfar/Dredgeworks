"""Bounded numeric/public-market evidence for offline shadow replay; no RPC payloads."""

import json
from pathlib import Path


class ReplayTape:
    def __init__(self, folder, limit=256 * 1024 * 1024):
        self.path = Path(folder) / "replay_inputs.jsonl"
        self.limit = limit
        self.size = self.path.stat().st_size if self.path.exists() else 0
        self.stopped = False

    def record(self, kind, at, data):
        if self.stopped:
            return
        line = (
            json.dumps(
                {"kind": kind, "at": at, "data": data},
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        )
        try:
            if self.size + len(line.encode()) > self.limit:
                raise OverflowError()
            with self.path.open("a") as out:
                out.write(line)
            self.size += len(line.encode())
        except (OSError, OverflowError) as error:
            self.stopped = True
            try:
                (self.path.parent / "REPLAY_INCOMPLETE.json").write_text(
                    json.dumps(
                        {"at": at, "reason": type(error).__name__, "bytes": self.size}
                    )
                )
            except OSError:
                pass
