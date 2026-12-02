"""Local-only historical FX convention; absence never falls back to live spot."""

from datetime import datetime
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo


class DailyFeatureFX:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.cache = {}

    def __call__(self, graduation):
        date = datetime.fromtimestamp(graduation, ZoneInfo("America/Toronto"))
        day = date.date().isoformat()
        if day not in self.cache:
            path = self.directory / f"fx_{day}.json"
            value = json.loads(path.read_text())
            cutoff = date.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            rate = value["usd_per_quote"]
            candle = value.get("candle", {})
            if (
                value.get("day") != day
                or value.get("quote_asset") != "SOL"
                or value.get("available_at_epoch", float("inf")) > cutoff
                or not math.isfinite(rate)
                or rate <= 0
                or candle.get("forward_filled", False)
                or candle.get("start_epoch", float("inf")) + 60
                != value.get("available_at_epoch")
                or candle.get("close_usd") != rate
            ):
                raise ValueError(
                    "Feature FX must be a verified pre-day SOL/USD reference"
                )
            self.cache[day] = rate
        return self.cache[day]
