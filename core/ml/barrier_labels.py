"""First price-barrier touch on a time-complete, ordered relative log-price tape."""

import math
import numpy as np


def first_touch(age, log_price, duration, upper=0.20, lower=0.05, horizon=300):
    """Return {-100: incomplete, -1: downside, 0: expiry, 1: upside}, touch row.

    Caller guarantees every relevant mark up to duration-300 is present. Last ten
    minutes excluded because source caches omit the final five-minute price tape.
    Subsequent rows at the same timestamp remain subsequent ordered observations.
    """
    age = np.asarray(age)
    price = np.asarray(log_price, dtype=float)
    n = len(age)
    if n != len(price) or not np.isfinite(price).all() or np.any(np.diff(age) < 0):
        raise ValueError("Invalid or unordered tape")
    if not (upper > 0 and 0 < lower < 1 and horizon > 0):
        raise ValueError("Invalid barriers")
    size = 1 << max(0, (n - 1).bit_length())
    hi = np.full(2 * size, -np.inf)
    lo = np.full(2 * size, np.inf)
    hi[size : size + n] = price
    lo[size : size + n] = price
    for node in range(size - 1, 0, -1):
        hi[node] = max(hi[2 * node], hi[2 * node + 1])
        lo[node] = min(lo[2 * node], lo[2 * node + 1])
    labels = np.full(n, -100, np.int8)
    touch = np.full(n, -1, np.int32)
    up = math.log1p(upper)
    down = math.log1p(-lower)
    right = np.searchsorted(age, age + horizon, side="right")
    for i in np.flatnonzero(age < duration - 2 * horizon):
        start = i + 1
        end = int(right[i])
        a = price[i] + up
        b = price[i] + down
        stack = [(1, 0, size)]
        hit = -1
        while stack:
            node, left, r = stack.pop()
            if r <= start or left >= end or (hi[node] < a and lo[node] > b):
                continue
            if r - left == 1:
                hit = left
                break
            mid = (left + r) // 2
            stack.append((2 * node + 1, mid, r))
            stack.append((2 * node, left, mid))
        labels[i] = 0 if hit < 0 else (1 if price[hit] >= a else -1)
        touch[i] = hit
    return labels, touch
