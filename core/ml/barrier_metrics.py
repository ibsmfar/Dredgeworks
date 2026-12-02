"""Preserved equal-coin barrier evaluation (80/20 active/quiet weighting).

These are research metrics, not execution accounting. Threshold selection retains
the original 20-coin/two-day rule; bootstrap retains seed 707 and 500 draws.
"""

import numpy as np


def weights(d, kind=None):
    ids = d["ids"]
    n = int(ids.max()) + 1
    counts = [np.bincount(ids[d["k"] == k], minlength=n) for k in (0, 1)]
    both = (counts[0] > 0) & (counts[1] > 0)
    w = np.zeros(len(ids))
    for k in (0, 1):
        if kind is not None and k != kind:
            continue
        m = d["k"] == k
        mass = (
            np.where(both[ids[m]], 0.8 if k == 0 else 0.2, 1.0) if kind is None else 1.0
        )
        w[m] = mass / counts[k][ids[m]]
    return w


def decision(d, y, p, cutoff, kind=0):
    m = d["k"] == kind
    if not m.any():
        return None
    truth = y[m]
    prediction = p[m] >= cutoff
    w = weights(d, kind)[m]
    w /= w.sum()
    cm = np.bincount(2 * truth + prediction, weights=w, minlength=4).reshape(2, 2)
    raw = np.bincount(2 * truth + prediction, minlength=4).reshape(2, 2)
    tp = cm.diagonal()
    actual = cm.sum(1)
    predicted = cm.sum(0)
    precision = np.divide(tp, predicted, out=np.zeros(2), where=predicted > 0)
    recall = np.divide(tp, actual, out=np.zeros(2), where=actual > 0)
    f1 = np.divide(
        2 * precision * recall,
        precision + recall,
        out=np.zeros(2),
        where=(precision + recall) > 0,
    )
    called = m & (p >= cutoff)
    mass = weights(d, kind)
    denominator = mass[called].sum()
    outcomes = {
        name: float(mass[called & (d["outcome"] == value)].sum() / denominator)
        if denominator
        else None
        for value, name in [(-1, "downside_first"), (0, "expiry"), (1, "upside_first")]
    }
    return dict(
        cutoff=float(cutoff),
        accuracy=float(tp.sum()),
        precision=precision.tolist(),
        recall=recall.tolist(),
        f1=f1.tolist(),
        macro_f1=float(f1.mean()),
        balanced_accuracy=float(recall.mean()),
        confusion_equal_coin=cm.tolist(),
        confusion_counts=raw.tolist(),
        raw_support=raw.sum(1).tolist(),
        prevalence=float(actual[1]),
        coverage=float(predicted[1]),
        called_rows=int(called.sum()),
        called_coins=int(len(np.unique(d["ids"][called]))),
        called_outcomes=outcomes,
    )


def scores(d, y, p, kind=0):
    from sklearn.metrics import average_precision_score, roc_auc_score

    m = d["k"] == kind
    if not m.any():
        return None
    q = np.clip(p[m], 1e-15, 1 - 1e-15)
    yy = y[m]
    w = weights(d, kind)[m]
    w /= w.sum()
    result = decision(d, y, p, 0.5, kind)
    result.update(
        log_loss=float(np.dot(w, -yy * np.log(q) - (1 - yy) * np.log1p(-q))),
        brier=float(np.dot(w, (q - yy) ** 2)),
        average_precision=float(average_precision_score(yy, q, sample_weight=w))
        if yy.any()
        else None,
        auc=float(roc_auc_score(yy, q, sample_weight=w))
        if len(np.unique(yy)) == 2
        else None,
        mean_probability=float(np.dot(w, q)),
    )
    result["probability_quantiles_raw_by_truth"] = {
        str(c): np.quantile(q[yy == c], [0, 0.1, 0.25, 0.5, 0.75, 0.9, 1]).tolist()
        if (yy == c).any()
        else None
        for c in (0, 1)
    }
    bins = np.minimum((q * 10).astype(int), 9)
    result["reliability"] = [
        dict(
            bin=b,
            mass=float(w[bins == b].sum()),
            predicted=float(np.average(q[bins == b], weights=w[bins == b])),
            observed=float(np.average(yy[bins == b], weights=w[bins == b])),
        )
        for b in range(10)
        if (bins == b).any()
    ]
    return result


def thresholds(d, p, rows, target, *, floors=(0.4, 0.5, 0.6, 0.7)):
    m = d["k"] == 0
    yy = d[target][m]
    q = p[m]
    w = weights(d, 0)[m]
    ids = d["ids"][m]
    order = np.argsort(-q, kind="stable")
    q = q[order]
    yy = yy[order]
    w = w[order]
    ids = ids[order]
    ends = np.flatnonzero(np.r_[q[:-1] != q[1:], True])
    tp = np.cumsum(w * yy)[ends]
    mass = np.cumsum(w)[ends]
    precision = tp / mass
    recall = tp / np.sum(w * yy)
    coin_first = np.zeros(len(ids), int)
    coin_first[np.unique(ids, return_index=True)[1]] = 1
    coins = np.cumsum(coin_first)[ends]
    day_ids = np.array([rows[i]["day"] for i in ids])
    day_first = np.zeros(len(ids), int)
    day_first[np.unique(day_ids, return_index=True)[1]] = 1
    days = np.cumsum(day_first)[ends]
    result = {}
    for floor in floors:
        eligible = np.flatnonzero((precision >= floor) & (coins >= 20) & (days == 2))
        if not len(eligible):
            result[str(floor)] = dict(attainable=False)
            continue
        # Descending score order: first maximum recall breaks ties toward a higher cutoff.
        j = eligible[np.argmax(recall[eligible])]
        cutoff = float(q[ends[j]])
        result[str(floor)] = dict(
            attainable=True,
            cutoff=cutoff,
            development=decision(d, d[target], p, cutoff),
            called_days=int(days[j]),
        )
    return result


def bootstrap(d, y, p, cutoff):
    w = weights(d, 0)
    pred = p >= cutoff
    n = int(d["ids"].max()) + 1
    terms = np.stack(
        [
            np.bincount(d["ids"], weights=w * mask, minlength=n)
            for mask in [(y == 1) & pred, (y == 0) & pred, (y == 1) & ~pred]
        ],
        axis=1,
    )
    rng = np.random.default_rng(707)
    counts = rng.multinomial(n, np.full(n, 1 / n), size=500)
    totals = counts @ terms
    precision = np.divide(
        totals[:, 0],
        totals[:, 0] + totals[:, 1],
        out=np.full(500, np.nan),
        where=(totals[:, 0] + totals[:, 1]) > 0,
    )
    recall = np.divide(
        totals[:, 0],
        totals[:, 0] + totals[:, 2],
        out=np.full(500, np.nan),
        where=(totals[:, 0] + totals[:, 2]) > 0,
    )
    return dict(
        precision_95=np.nanquantile(precision, [0.025, 0.975]).tolist()
        if np.isfinite(precision).any()
        else None,
        recall_95=np.nanquantile(recall, [0.025, 0.975]).tolist()
        if np.isfinite(recall).any()
        else None,
        method="500 whole-coin bootstrap draws; does not capture uncertainty from new market days",
    )
