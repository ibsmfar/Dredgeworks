#!/usr/bin/env python3
"""Causal reference-market prices used by historical and live model features."""

from __future__ import annotations

import bisect
import json
import math
import statistics
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class CompletedCandle:
    start_epoch: int
    seconds: int
    close_usd: float

    @property
    def known_epoch(self) -> int:
        """First epoch at which the completed close may be used causally."""

        return self.start_epoch + self.seconds


class CausalReferenceSeries:
    """Stepwise price series indexed by when each candle close became known."""

    def __init__(self, candles: list[CompletedCandle]):
        if not candles:
            raise ValueError("reference series is empty")
        ordered = sorted(candles, key=lambda item: item.start_epoch)
        if len({item.start_epoch for item in ordered}) != len(ordered):
            raise ValueError("reference series contains duplicate candle starts")
        for left, right in zip(ordered, ordered[1:]):
            if right.start_epoch != left.start_epoch + left.seconds:
                raise ValueError(
                    f"reference candle gap: {left.start_epoch} -> {right.start_epoch}"
                )
        if any(item.seconds <= 0 or item.close_usd <= 0 for item in ordered):
            raise ValueError("reference candles must have positive duration and close")
        self.candles = ordered
        self.known_epochs = [item.known_epoch for item in ordered]
        self.prices = [item.close_usd for item in ordered]

    def at_or_before(self, epoch: int) -> float:
        """Return only a close that was fully known by ``epoch``."""

        index = bisect.bisect_right(self.known_epochs, epoch) - 1
        if index < 0:
            raise ValueError(f"no completed reference candle known by epoch {epoch}")
        return self.prices[index]

    def return_over(self, epoch: int, seconds: int) -> float:
        current = self.at_or_before(epoch)
        prior = self.at_or_before(epoch - seconds)
        return current / prior - 1.0

    def realized_volatility(self, epoch: int, seconds: int) -> float:
        lower = epoch - seconds
        left = bisect.bisect_right(self.known_epochs, lower)
        right = bisect.bisect_right(self.known_epochs, epoch)
        prices = [self.at_or_before(lower), *self.prices[left:right]]
        if len(prices) < 2:
            return 0.0
        returns = [math.log(b / a) for a, b in zip(prices, prices[1:])]
        return statistics.pstdev(returns) if len(returns) > 1 else abs(returns[0])


@lru_cache(maxsize=8)
def load_reference_series(path_text: str) -> CausalReferenceSeries:
    path = Path(path_text)
    payload = json.loads(path.read_text())
    seconds = int(payload["granularity_seconds"])
    candles = [
        CompletedCandle(
            start_epoch=int(row["start_epoch"]),
            seconds=seconds,
            close_usd=float(row["close_usd"]),
        )
        for row in payload["candles"]
    ]
    return CausalReferenceSeries(candles)
