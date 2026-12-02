"""Causal transaction features, matching frozen float32 transforms; no Torch.

Only transaction-end predictions. Quiet rows are not entry signals. Price/volume
windows use (t-window, t], with the same first-swap fallback as frozen preparation.
"""

from collections import deque
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class Swap:
    buy: bool
    quote_amount: float
    token_amount: float
    quote_reserve_after: float


def F(x):
    return float(np.float32(x))


class Features:
    def __init__(self, graduation, quote_usd):
        if not math.isfinite(quote_usd) or quote_usd <= 0:
            raise ValueError("Invalid FX")
        self.graduation = graduation
        self.fx = quote_usd
        self.volume = 0.0
        self.first = None
        self.price = None
        self.high = None
        self.price_time = None
        self.last_t = None
        self.last_order = None
        self.first_log = None
        self.anchor = None
        self.trades = deque()
        self.swaps = deque()
        self.ds = 0.0
        self.ds2 = 0.0
        self.dn = 0
        self.delta_anchor = (0.0, 0.0, 0.0)

    def update(self, t, order, swaps):
        if (
            not swaps
            or t < self.graduation
            or (self.last_t is not None and t < self.last_t)
        ):
            raise ValueError("Missing swaps or reversed time")
        if self.last_order is not None and order <= self.last_order:
            raise ValueError("Duplicate/reversed order")

        prior_log = (
            F(math.log(self.price / self.first)) if self.price is not None else None
        )
        size = 0.0
        net = 0.0
        for swap in swaps:
            if any(
                not math.isfinite(val) or val < 0
                for val in (
                    swap.quote_amount,
                    swap.token_amount,
                    swap.quote_reserve_after,
                )
            ):
                raise ValueError("Invalid swap amount")
            zero = not swap.buy and swap.token_amount > 0 and swap.quote_amount == 0
            if not zero and (swap.quote_amount <= 0 or swap.token_amount <= 0):
                raise ValueError("Unresolved price")
            if zero and self.price is None:
                raise ValueError("No initial price")

            price = self.price if zero else swap.quote_amount / swap.token_amount
            self.first = price if self.first is None else self.first
            self.high = max(self.high or price, price)

            usd = swap.quote_amount * self.fx
            self.volume += usd
            size += usd
            net += usd if swap.buy else -usd

            # Training rolling sums reconstruct amounts from float32 log amounts.
            quantized_usd = math.expm1(F(math.log1p(usd)))
            self.swaps.append((t, quantized_usd, quantized_usd if swap.buy else 0.0))
            if not zero:
                self.price = price
                self.price_time = t
            if self.first_log is None:
                self.first_log = F(math.log(price / self.first))

        logp = F(math.log(self.price / self.first))
        prior = [row for row in self.trades if row[0] > t - 120]
        mean_prior_size = sum(row[2] for row in prior) / len(prior) if prior else 0
        delta = 0.0 if prior_log is None else logp - prior_log
        has_delta = prior_log is not None

        self.ds += delta
        self.ds2 += delta * delta
        self.dn += int(has_delta)
        self.trades.append(
            (t, logp, size, delta, has_delta, self.ds, self.ds2, self.dn)
        )

        while self.trades and self.trades[0][0] <= t - 300:
            expired = self.trades.popleft()
            self.anchor = expired[1]
            self.delta_anchor = expired[5:8]
        while self.swaps and self.swaps[0][0] <= t - 150:
            self.swaps.popleft()

        returns = []
        for window in (30, 120, 300):
            marks = [row[1] for row in self.trades if row[0] <= t - window]
            anchor = (
                marks[-1]
                if marks
                else (self.anchor if self.anchor is not None else self.first_log)
            )
            returns.append(F(logp - anchor))

        volumes = []
        for window in (30, 120):
            rows = [row for row in self.swaps if row[0] > t - window]
            total = sum(row[1] for row in rows)
            buy_vol = sum(row[2] for row in rows)
            volumes.extend(
                (F(math.log1p(total)), F(buy_vol / total if total > 1e-9 else 0.5))
            )

        counts = [
            F(math.log1p(sum(row[0] > t - window for row in self.trades)))
            for window in (30, 120)
        ]

        prior_sums = [row[5:8] for row in self.trades if row[0] <= t - 120]
        ps, ps2, pn = prior_sums[-1] if prior_sums else self.delta_anchor
        count = self.dn - pn
        mean_delta = (self.ds - ps) / count if count else 0.0
        variance = (self.ds2 - ps2) / count - mean_delta**2 if count else 0.0
        vol = F(math.sqrt(max(variance, 0.0)))

        recent_vol = sum(row[1] for row in self.swaps if row[0] > t - 30)
        previous_vol = sum(row[1] for row in self.swaps if t - 150 < row[0] <= t - 30)
        recent_count = sum(row[0] > t - 30 for row in self.trades)
        previous_count = sum(t - 150 < row[0] <= t - 30 for row in self.trades)

        row = [
            math.copysign(math.log1p(abs(net)), net),
            F(delta),
            math.log1p(0 if self.last_t is None else t - self.last_t),
            F(math.log1p(swaps[-1].quote_reserve_after * self.fx)),
            F((t - self.graduation) / 43200),
            F(math.log1p(self.volume)),
            logp,
            F(self.price / self.high - 1),
            1.0,
            F(math.log1p(t - self.price_time)),
            *returns,
            *volumes,
            *counts,
            vol,
            F(math.log1p(size / mean_prior_size))
            if mean_prior_size > 1e-9
            else float("nan"),
            F(math.log1p(recent_vol * 4 / previous_vol))
            if previous_vol > 1e-9
            else float("nan"),
            F(math.log1p(recent_count * 4 / previous_count))
            if previous_count > 0
            else float("nan"),
            float(not prior),
        ]
        self.last_t = t
        self.last_order = order
        assert len(row) == 24
        valid_price = not (not swaps[-1].buy and swaps[-1].quote_amount == 0)
        return np.asarray(row, np.float32), valid_price
