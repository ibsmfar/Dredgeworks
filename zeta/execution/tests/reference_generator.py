# Offline-only reference generator in the old preparation interpreter.
import json, math, numpy as np
from core.decoding.records import Swap
from core.ml.quiet_features import events
from core.ml.window_features import extras
from core.ml.window_features import context

# Reproduce transaction-stage transformation independently without importing LightGBM.
rng = np.random.default_rng(73)
txs = []
t = 1000
for i in range(300):
    t += int(rng.choice([0, 0, 1, 5, 30, 60, 121, 350]))
    tx = []
    for j in range(int(rng.integers(1, 5))):
        q = float(rng.uniform(0.001, 8))
        price = float(rng.uniform(0.00001, 0.00002))
        buy = bool(rng.integers(2))
        if i > 0 and i % 29 == 0 and j == 0:
            buy = False
            q = 0.0
        tx.append(
            Swap(
                str(i),
                i,
                0,
                j,
                t,
                buy,
                q,
                q / price if q else 1.0,
                float(rng.uniform(1, 1000)),
                int(q * 1e9),
            )
        )
    txs.append(tx)
xs = []
ts = []
ends = []
size = []
begin = []
net = []
indices = []
for x, stamp, p, kind, real, digest in events(lambda: iter(txs), 1000, 150.0, t + 1):
    n = len(x)
    start = len(ts)
    xs.extend(x.numpy())
    ts.extend([stamp - 1000] * n)
    ends.extend([False] * n)
    size.extend([0.0] * n)
    net.extend([0.0] * n)
    begin.extend(range(start, start + n))
    if real:
        tx = txs[len(indices)]
        ends[-1] = True
        size[-1] = sum(s.quote_amount * 150 for s in tx)
        net[-1] = sum(s.quote_amount * 150 * (1 if s.buy else -1) for s in tx)
        begin[-1] = start
        indices.append(len(ts) - 1)
x = np.array(xs)
ts = np.array(ts)
ends = np.array(ends)
size = np.array(size)
begin = np.array(begin)
net = np.array(net)
idx = np.arange(len(x))
full = np.concatenate(
    [x, extras(x, ts, ends), context(x, ts, ends, size, begin)], axis=1
)
z = full[:, :25].astype(float).copy()
z[:, 0] = np.sign(net) * np.log1p(abs(net))
before = np.maximum(begin - 1, 0)
z[ends, 2] = x[ends, 7] - x[before[ends], 7]
prev = np.r_[-1, np.maximum.accumulate(np.where(ends, idx, -1))[:-1]]
z[ends & (prev < 0), 2] = 0
gap = np.where(prev >= 0, ts - ts[np.maximum(prev, 0)], 0)
z[ends, 3] = np.log1p(gap[ends])
out = {
    "graduation": 1000,
    "fx": 150.0,
    "transactions": [
        [
            {
                "buy": s.buy,
                "quote_amount": s.quote_amount,
                "token_amount": s.token_amount,
                "quote_reserve_after": s.quote_reserve_after,
            }
            for s in tx
        ]
        for tx in txs
    ],
    "times": [tx[0].timestamp for tx in txs],
}
from pathlib import Path

p = Path("zeta/execution/tests/fixtures")
(p / "features.json").write_text(json.dumps(out))
np.save(
    p / "expected.npy",
    z[indices][:, [j for j in range(25) if j != 1]].astype(np.float32),
)
print("Reference generated", len(indices))
