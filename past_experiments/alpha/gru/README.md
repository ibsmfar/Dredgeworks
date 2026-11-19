# Alpha GRU implementation and research diagnostics

Current status: [local diagnosis](../../../docs/alpha/gru/TRIAGE_2026-09-30.md) is in progress under new
October 1 authorization, excluding extra practice/update frequency. The old
[parallel exploratory search](../../../docs/alpha/gru/SEARCH.md) remains stopped by the user;
monitoring paused. All16 initial fits and one finalist rerun finished; three reruns
were interrupted. No automatic restart authorized. The eleven-input quiet-aware
initial winner scored .3663 training / .3684 validation active macro-F1 in frozen
replay. See the [current context and task handoff](../../../docs/ALPHA_STRATEGY_DESIGN_2026-09-16.md#40-september-30-update-current-authority-and-task-status).
The nine-input scaffold described below is historical, not the latest experiment.

Run from `/Users/ibrahim/anon_code/kill_trenches`:

```sh
.venv-rl/bin/python -m unittest alpha.gru.test_setup alpha.gru.test_trial -v
```

The existing environment supplies PyTorch 2.8.0; the environment's historical
name does not mean this code uses RL. No packages or existing services were changed.
`requirements.txt` records the tested dependency for a future dedicated environment.

## Contract

One shared, unidirectional GRU; configurable default of one layer and 32 hidden
values. This is an initial engineering default, not a tuned architecture.
Exactly nine prepared feature values, without ownership or missing-value channels,
enter the network. A linear head returns five logits. Softmax gives probabilities for
five-minute returns: `<-20%`, `[-20%,-5%)`, `[-5%,5%)`, `[5%,20%)`, `>=20%`.
These are endpoint-return buckets, not actions, terminal outcomes, or path forecasts.
An initialized model's outputs are random/untrained and must not drive trades.

`features.py` calculates tracked context causally: cumulative absolute volume,
age, return from first positive execution price, and drawdown from observed high.
Execution price is fee-exclusive quote exchanged divided by tokens exchanged.
Approved zero-output SELL exception: positive tokens sold for zero quote retain
the last positive price for price-derived context, without refreshing its timestamp.
Such transaction-final events do not expose or score a forecast and do not enter
the target price tape. See [policy and verification](../../../docs/alpha/gru/ZERO_OUTPUT_POLICY.md).
A daily quote/USD rate must be supplied by the caller and available at the start
of the graduation day; it stays fixed for that coin, including across midnight.
Prices can remain quote-denominated internally because the constant conversion
cancels in return ratios. Missing/zero-amount prices do not replace prior valid prices.

The ordered inputs are direction, swap USD, price change, elapsed seconds, physical
quote reserve USD, age, cumulative USD volume, return since start, and drawdown.
Both ownership inputs are omitted for this version. `contract.py` defines this
schema; the network does not perform transformations, imputation or eligibility
filtering. `features.py` is upstream preparation and `runtime.py` is an adapter.
The schema version is `alpha-gru-v2-nine-features`; old 22-channel checkpoints
are intentionally rejected rather than silently reshaped.

On the first valid-priced observation, price change, elapsed time,
return since start and drawdown initialize to zero. Unresolved required values
(such as unknown reserves or undefined prices outside the approved zero-output-sell exception) raise an upstream error
before the network is called. No fill/drop/reconstruction policy is invented.
The session does not advance on such errors; the caller must resolve them before
continuing. A genuine numerical zero is not missing data.

## Provisional numerical transforms

| Input | Transform |
|---|---|
| Direction | 0/1 |
| Swap USD, physical quote-reserve USD, cumulative USD | log1p |
| Elapsed seconds | log1p |
| Age seconds | divide by 43,200 |
| Price change, return since start | log1p(simple return), i.e. log price ratio |
| Drawdown | unchanged fraction in [-1,0] |

These transform choices are a versioned scaffold, not evidence of predictive
benefit. Optional standardization is fit explicitly on transformed training
observations only; no real-data statistics have been fitted. Binary, age,
and drawdown channels are not standardized. Missing values are not imputed or
encoded into extra input channels. No future coin maxima,
clipping of real extremes, or per-coin whole-history normalization is used.
The fit API does not select training dates. The agreed future training loss gives
each coin equal total weight: average valid forecast errors within each coin,
then average those coin means. No spaced-time grading is adopted. The one-coin
trial sums each chunk's eligible losses divided by that coin's total valid-label
count, rather than equally weighting differently sized chunks. With changing
weights and Adam updates, this is not numerically one full-coin gradient step.
There is no multi-coin trainer yet. Loss weighting does not determine scaler weighting.

## Sequence and inference interfaces

`AlphaGRU.forward` accepts `[coins,time,9]`, optional hidden state and sequence
lengths. Packed sequences prevent padding from altering final memory; returned
valid masks identify non-padding outputs. Coin histories must never be joined
without resetting state. At training chunk boundaries a future trainer must
explicitly carry/detach state and define its backpropagation window.

`CoinSession` owns tracked and learned context for ONE coin. Construct a fresh
session for a new coin; pass the same model to multiple sessions. It accepts only
complete primary-pool swap transactions, processes internal swaps in chain order,
and exposes only the final forecast. It runs inference without gradients and
never updates model weights. Invalid input must not partially advance context.
Calls are serial; concurrency, eviction, reconnect recovery and durable per-coin
session snapshots are not yet implemented.

The first transaction's individual fee-exclusive buy amount >=100 SOL excludes
the session before memory advances. Two smaller buys are not summed. Exact
lamports must match the supplied SOL amount. This gate applies only to the first
observed swap transaction, not later buys. Non-SOL pools remain unresolved rather
than silently passing. This is a provisional eligibility rule, not a scam label.
The future data loader must apply this gate before fitting scalers or including
coins in training/evaluation; the neural network itself is not an eligibility filter.

## Boundaries

The caller must establish pool membership, transaction completeness, causal order,
and that the first supplied swap transaction really is the opening one. The adapter
must not silently start an eligible session midway through history. Whole-transaction
features are available only after receipt; no forecast may be scored as though an
internal swap were a tradable observation. Future losses must mask non-final internal
events as well as padding. This padding/loss mask is not an input missing-value
channel. Fixed graduation-day FX still requires upstream availability checks.

Checkpoint helpers persist model configuration/weights and normalization state
with a versioned schema, feature order and forecast contract. Synthetic roundtrips
and reloading the first real trial checkpoint have been verified.

The [one-coin trial harness](../../../docs/alpha/gru/TRIAL.md) now supplies a read-only archive adapter,
rolling labels, a bounded sequential training pass and frozen-weight replay.
One authorized real-coin epoch and frozen replay completed; see the
[September 18 result](../../../docs/alpha/gru/ONE_COIN_RESULT_2026-09-18.md). Probability loss did not improve.
Historical ownership enrichment, held-out evaluation, multi-coin training,
backtesting, and live training/trading remain out of scope.

The [multi-coin trainer](../../../docs/alpha/gru/MULTICOIN.md) has subsequently been implemented and
synthetic-tested, but no multi-coin Emerald run or held-out evaluation has started.
See that document for equal-coin updates, split guards and early stopping.
