"""Preserved Alpha/Zeta rolling features over ordered transaction rows.

Input column positions, same-second ordering, dtypes and NaN policy are part of
this historical contract. Other feature engines are separate implementations.
"""

import numpy as np

EXTRA = [
    "return_30s_log",
    "return_120s_log",
    "return_300s_log",
    "volume_30s_log1p",
    "buy_share_30s",
    "volume_120s_log1p",
    "buy_share_120s",
    "transaction_count_30s_log1p",
    "transaction_count_120s_log1p",
    "volatility_120s",
]
NAMES = [
    "transaction_size_vs_prior_mean120_log1p",
    "volume_rate30_vs_prior120_log1p",
    "transaction_rate30_vs_prior120_log1p",
    "no_prior_activity120",
    "transaction_size_vs_prior_reserve_log1p",
]


def extras(x, ts, ends):
    """Only current/past rows. Windows (t-window,t]; young anchors use first mark."""
    n = len(x)
    idx = np.arange(n)
    p = x[:, 7].astype(np.float64)
    q = np.expm1(x[:, 1].astype(np.float64))
    b = q * x[:, 0]

    def prefix(v):
        return np.r_[0.0, np.cumsum(v)]

    pq, pb, pc = prefix(q), prefix(b), prefix(ends.astype(float))
    # Price increments between transaction-end marks, excluding internal execution swings.
    marks = np.flatnonzero(ends)
    dr = np.zeros(n)
    dc = np.zeros(n)
    if len(marks) > 1:
        dr[marks[1:]] = np.diff(p[marks])
        dc[marks[1:]] = 1
    ps, ps2, pn = prefix(dr), prefix(dr * dr), prefix(dc)
    last = np.maximum.accumulate(np.where(ends, idx, 0))
    columns = []
    for w in (30, 120, 300):
        left = np.minimum(np.searchsorted(ts, ts - w, side="right"), idx + 1)
        anchor = last[np.maximum(left - 1, 0)]
        columns.append(p - p[anchor])
    for w in (30, 120):
        left = np.minimum(np.searchsorted(ts, ts - w, side="right"), idx + 1)
        total = np.maximum(pq[idx + 1] - pq[left], 0)
        buy = np.clip(pb[idx + 1] - pb[left], 0, total)
        columns.extend(
            [
                np.log1p(total),
                np.divide(buy, total, out=np.full(n, 0.5), where=total > 1e-9),
            ]
        )
    for w in (30, 120):
        left = np.minimum(np.searchsorted(ts, ts - w, side="right"), idx + 1)
        columns.append(np.log1p(np.maximum(pc[idx + 1] - pc[left], 0)))
    left = np.minimum(np.searchsorted(ts, ts - 120, side="right"), idx + 1)
    count = pn[idx + 1] - pn[left]
    mean = np.divide(ps[idx + 1] - ps[left], count, out=np.zeros(n), where=count > 0)
    variance = (
        np.divide(ps2[idx + 1] - ps2[left], count, out=np.zeros(n), where=count > 0)
        - mean**2
    )
    columns.append(np.sqrt(np.maximum(variance, 0)))
    z = np.stack(columns, 1).astype(np.float32)
    assert np.isfinite(z).all()
    return z


def context(x, ts, ends, txsize, begin):
    n = len(x)
    ii = np.arange(n)
    q = np.expm1(x[:, 1].astype(float))
    pref = np.r_[0.0, np.cumsum(q)]
    pc = np.r_[0.0, np.cumsum(ends)]
    pt = np.r_[0.0, np.cumsum(txsize)]
    left = np.searchsorted(ts, ts - 120, side="right")
    before = np.where(ends, begin, ii + 1)
    left = np.minimum(left, before)
    cnt = pc[before] - pc[left]
    total = pt[before] - pt[left]
    mean = np.divide(total, cnt, out=np.zeros(n), where=cnt > 0)
    size = np.divide(txsize, mean, out=np.full(n, np.nan), where=mean > 1e-9)
    b30 = np.minimum(np.searchsorted(ts, ts - 30, side="right"), ii + 1)
    b150 = np.minimum(np.searchsorted(ts, ts - 150, side="right"), b30)
    recent = pref[ii + 1] - pref[b30]
    previous = pref[b30] - pref[b150]
    vr = np.divide(recent * 4, previous, out=np.full(n, np.nan), where=previous > 1e-9)
    nc = pc[ii + 1] - pc[b30]
    oc = pc[b30] - pc[b150]
    cr = np.divide(nc * 4, oc, out=np.full(n, np.nan), where=oc > 0)
    mark = np.maximum.accumulate(np.where(ends, ii, -1))
    previous_mark = np.r_[-1, mark[:-1]]
    res = np.full(n, np.nan)
    good = previous_mark >= 0
    res[good] = np.expm1(x[previous_mark[good], 4].astype(float))
    dep = np.divide(txsize, res, out=np.full(n, np.nan), where=res > 1e-9)
    return np.stack(
        [
            np.log1p(size),
            np.log1p(np.maximum(vr, 0)),
            np.log1p(np.maximum(cr, 0)),
            cnt == 0,
            np.log1p(dep),
        ],
        axis=1,
    ).astype(np.float32)
