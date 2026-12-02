"""Preserved trade/quiet-time feature preparation, separate from model fitting.

Uses Torch tensors as the original numerical representation; importing this
module never constructs a forecasting model or runs a training loop.
"""

from bisect import bisect_right
from dataclasses import asdict, dataclass
import hashlib
import math
import torch
from .input_contract import FEATURES as OLD_FEATURES
from .tracked_features import TrackedContext, transform, is_zero_output_sell
from .return_labels import return_bucket

SCHEMA = "alpha-quiet-v1-eleven-features"
FEATURES = (*OLD_FEATURES, "is_trade", "price_age_seconds_log1p")


class Context:
    """Same causal updater for historical replay or a live caller supplying ticks."""

    def __init__(self, graduation, fx):
        self.tracked = TrackedContext(graduation, fx)
        self.last_row = None
        self.tx_order = None
        self.last_tick = None

    def trade(self, swaps):
        if not swaps:
            raise ValueError("Empty transaction")
        if (
            len(
                {(s.signature, s.slot, s.transaction_index, s.timestamp) for s in swaps}
            )
            != 1
        ):
            raise ValueError("Transaction identity mismatch")
        key = (swaps[0].slot, swaps[0].transaction_index)
        if self.tx_order is not None and key <= self.tx_order:
            raise ValueError("Transaction reversal")
        if self.last_tick is not None and swaps[0].timestamp <= self.last_tick:
            raise ValueError("Trade must precede a tick at the same timestamp")
        rows = []
        for swap in swaps:
            row = self.tracked.update(swap)
            x = transform(row)
            rows.append(
                torch.cat(
                    (
                        x,
                        torch.tensor(
                            [
                                1.0,
                                math.log1p(
                                    swap.timestamp - self.tracked.previous_price_time
                                ),
                            ]
                        ),
                    )
                )
            )
            self.last_row = row
        self.tx_order = key
        # Zero-output sell remains context but not a graded real-trade origin.
        return torch.stack(rows), not is_zero_output_sell(swaps[-1])

    def quiet(self, t):
        tr = self.tracked
        if self.last_row is None or t < tr.previous_time + 60:
            raise ValueError(
                "Quiet tick requires a price and at least 60 seconds without swaps"
            )
        if self.last_tick is not None and t <= self.last_tick:
            raise ValueError("Repeated/reversed tick")
        row = dict(self.last_row)
        row.update(
            buy_direction=0.0,
            swap_usd=0.0,
            price_change=0.0,
            elapsed_seconds=t - tr.previous_time,
            age_seconds=t - tr.graduation,
        )
        self.last_tick = t
        return torch.cat(
            (
                transform(row),
                torch.tensor([0.0, math.log1p(t - tr.previous_price_time)]),
            )
        )[None]


def events(factory, graduation, fx, end):
    """Trade priority on clock ties. Tick each 60s since last swap until coverage end."""
    ctx = Context(graduation, fx)
    tick = None
    digest = hashlib.sha256()
    for swaps in factory():
        t = swaps[0].timestamp
        if t >= end:
            raise ValueError("Trade outside coverage")
        while tick is not None and tick < t:
            yield (
                ctx.quiet(tick),
                tick,
                ctx.tracked.previous_price,
                1,
                False,
                digest.hexdigest(),
            )
            tick += 60
        x, scorable = ctx.trade(swaps)
        for swap in swaps:
            digest.update(repr(asdict(swap)).encode())
        yield (
            x,
            t,
            ctx.tracked.previous_price,
            0 if scorable else -1,
            True,
            digest.hexdigest(),
        )
        tick = t + 60
    while tick is not None and tick < end:
        yield (
            ctx.quiet(tick),
            tick,
            ctx.tracked.previous_price,
            1,
            False,
            digest.hexdigest(),
        )
        tick += 60


def group_shares(active, quiet):
    if active and quiet:
        return (0.8, 0.2)
    return (1.0 if active else 0.0, 1.0 if quiet else 0.0)


def weights(y, kinds):
    good = y != -100
    counts = [int((good & (kinds == k)).sum()) for k in (0, 1)]
    shares = group_shares(*counts)
    w = torch.zeros(len(y))
    for k, n in enumerate(counts):
        if n:
            w[good & (kinds == k)] = shares[k] / n
    return w, counts


@dataclass
class Coin:
    mint: str
    start: int
    end: int
    x: torch.Tensor
    y: torch.Tensor
    kinds: torch.Tensor
    w: torch.Tensor
    cuts: list
    audit: dict

    def batches(self):
        for a, b in self.cuts:
            yield self.x[a:b][None], self.y[a:b], self.kinds[a:b], self.w[a:b]


def prepare(factory, mint, start, end, fx, expected=None):
    """Decode once, store numerical inputs in RAM, then assign future labels separately."""
    xs = []
    origins = []
    marks_t = []
    marks_p = []
    cuts = []
    begin = n = 0
    block = None
    swaps = txs = quiet = 0
    digest = None
    for x, t, p, kind, real, digest in events(factory, start, fx, end):
        if len(x) > 2048:
            raise ValueError("Transaction exceeds chunk cap")
        current = (t - start) // 60
        if n > begin and (current != block or n - begin + len(x) > 2048):
            cuts.append((begin, n))
            begin = n
        block = current
        xs.append(x)
        n += len(x)
        origins.append((n - 1, t, p, kind))
        # Only real transactions update the price tape, never quiet ticks.
        if real:
            marks_t.append(t)
            marks_p.append(p)
            swaps += len(x)
            txs += 1
        else:
            quiet += 1
    if not n:
        raise ValueError("No initial price")
    cuts.append((begin, n))
    if expected and (
        digest != expected["digest"]
        or swaps != expected["swaps"]
        or txs != expected["transactions"]
    ):
        raise ValueError("Source differs from original cohort")
    x = torch.cat(xs)
    y = torch.full((n,), -100, dtype=torch.long)
    kinds = torch.full((n,), -1, dtype=torch.long)
    for i, t, p, kind in origins:
        kinds[i] = kind
        if kind < 0 or t + 300 >= end:
            continue
        j = bisect_right(marks_t, t + 300) - 1
        if j < 0:
            raise ValueError("No price anchor at target")
        y[i] = return_bucket(marks_p[j] / p - 1)
    w, counts = weights(y, kinds)
    if not torch.isfinite(x).all() or not torch.isclose(
        w.sum(), torch.tensor(1.0), atol=1e-5
    ):
        raise ValueError("Invalid prepared inputs or weight sum")
    audit = dict(
        swaps=swaps,
        transactions=txs,
        quiet_updates=quiet,
        active_labels=counts[0],
        quiet_labels=counts[1],
        digest=digest,
        weight_sums=[float(w[kinds == k].sum()) for k in (0, 1)],
        class_counts={
            str(k): torch.bincount(y[(y != -100) & (kinds == k)], minlength=5).tolist()
            for k in (0, 1)
        },
    )
    return Coin(mint, start, end, x, y, kinds, w, cuts, audit)
