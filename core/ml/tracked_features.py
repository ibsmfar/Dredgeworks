"""Causal tracked context and versioned input transforms; no archive I/O."""

import math
import torch
from core.decoding.records import Swap, is_zero_output_sell

from .input_contract import SCHEMA_VERSION, FEATURES, INPUT_SIZE


class TrackedContext:
    def __init__(self, graduation: int, daily_quote_usd: float):
        if not math.isfinite(daily_quote_usd) or daily_quote_usd <= 0:
            raise ValueError(
                "A positive, point-in-time daily quote/USD rate is required"
            )
        self.graduation = graduation
        self.fx = daily_quote_usd  # fixed for the coin; never refreshed mid-history
        self.volume = 0.0
        self.first_price = self.previous_price = self.high_price = None
        self.previous_time = self.previous_order = None
        self.previous_price_time = None

    def update(self, swap: Swap) -> dict:
        order = (swap.slot, swap.transaction_index, swap.event_index)
        if any(not isinstance(v, int) or v < 0 for v in order):
            raise ValueError("Explicit nonnegative chain/event order required")
        if self.previous_order is not None and order <= self.previous_order:
            raise ValueError("Duplicate or out-of-order swap")
        if swap.timestamp < self.graduation or (
            self.previous_time is not None and swap.timestamp < self.previous_time
        ):
            raise ValueError("Noncausal timestamp")
        for v in (swap.quote_amount, swap.token_amount, swap.quote_reserve_after):
            if v is not None and (not math.isfinite(v) or v < 0):
                raise ValueError("Amounts/reserves must be finite and nonnegative")
        amount = swap.quote_amount * self.fx
        volume = self.volume + amount
        price = (
            swap.quote_amount / swap.token_amount
            if swap.quote_amount > 0 and swap.token_amount > 0
            else None
        )
        if is_zero_output_sell(swap):
            if self.previous_price is None:
                raise ValueError(
                    "Zero-output sell before first positive price; policy unresolved"
                )
            price = self.previous_price  # held mark for features, not a fresh execution
        first = self.first_price if self.first_price is not None else price
        high = (
            max(self.high_price or price, price)
            if price is not None
            else self.high_price
        )
        row = dict(
            zip(
                FEATURES,
                (
                    float(swap.buy),
                    amount,
                    (
                        price / self.previous_price - 1
                        if self.previous_price is not None
                        else 0.0
                    )
                    if price is not None
                    else None,
                    swap.timestamp - self.previous_time
                    if self.previous_time is not None
                    else 0.0,
                    swap.quote_reserve_after * self.fx
                    if swap.quote_reserve_after is not None
                    else None,
                    swap.timestamp - self.graduation,
                    volume,
                    price / first - 1 if price is not None else None,
                    price / high - 1 if price is not None else None,
                ),
            )
        )
        if any(v is not None and not math.isfinite(v) for v in row.values()):
            raise ValueError("Nonfinite derived value")
        self.volume, self.first_price, self.high_price = volume, first, high
        if price is not None and not is_zero_output_sell(swap):
            self.previous_price = price
            self.previous_price_time = swap.timestamp
        self.previous_time, self.previous_order = swap.timestamp, order
        return row


def transform(row: dict) -> torch.Tensor:
    """Prepare nine complete values upstream; no imputation or mask channels."""
    if set(row) != set(FEATURES):
        raise ValueError("Expected exactly the nine feature fields")
    values = []
    for name in FEATURES:
        v = row[name]
        if v is None:
            raise ValueError(f"Unresolved input {name}; upstream handling required")
        if not math.isfinite(v):
            raise ValueError(f"Nonfinite {name}")
        if name in (
            "swap_usd",
            "elapsed_seconds",
            "quote_reserve_usd",
            "cumulative_usd",
        ):
            if v < 0:
                raise ValueError(f"Negative {name}")
            v = math.log1p(v)
        elif name in ("price_change", "return_since_start"):
            if v <= -1:
                raise ValueError("Log return requires positive execution prices")
            v = math.log1p(v)
        elif name == "age_seconds":
            v /= 43200.0  # units conversion, no future-dependent per-coin fitting
        values.append(v)
    x = torch.tensor(values, dtype=torch.float32)
    if not torch.isfinite(x).all():
        raise ValueError("Input exceeds float32 range")
    return x


class Standardizer:
    """Optional training-partition-only statistics; untouched channels keep units."""

    def __init__(self):
        self.mean = torch.zeros(len(FEATURES))
        self.scale = torch.ones(len(FEATURES))
        self.fitted = False

    def fit(self, values, *, split):
        if split != "train":
            raise ValueError("Fit normalization only on the training partition")
        if values.ndim != 2 or values.shape[1] != len(FEATURES) or values.shape[0] == 0:
            raise ValueError("Expected nonempty [observations,9] values")
        if not torch.isfinite(values).all():
            raise ValueError("Nonfinite fitting values")
        # Refit from scratch using complete, prepared training rows only.
        self.mean = torch.zeros(len(FEATURES))
        self.scale = torch.ones(len(FEATURES))
        for i, name in enumerate(FEATURES):
            if name in ("buy_direction", "age_seconds", "drawdown"):
                continue
            observed = values[:, i]
            if len(observed):
                self.mean[i] = observed.mean().detach().cpu()
                self.scale[i] = (
                    observed.std(unbiased=False).clamp_min(1e-6).detach().cpu()
                )
        self.fitted = True

    def encode(self, row):
        values = transform(row)
        normalized = (values - self.mean) / self.scale
        if not torch.isfinite(normalized).all():
            raise ValueError("Nonfinite normalized inputs")
        return normalized
