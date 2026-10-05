# Multi-coin trainer

First Emerald experiment is complete: [results](MULTICOIN_RESULT_2026-09-18.md).
Earlier implementation/status narrative below is historical, not current run status.

**Current execution status:** user subsequently authorized the complete experiment.
See [continuous run](CONTINUOUS_RUN.md) and its persisted status paths. This document's
earlier authorization/status paragraphs below describe the original implementation.
Unscorable coins now remain in the cohort with null scores and no optimizer step;
reported means/priors average scorable coins only, with coverage counts disclosed.

The user authorized implementation and verification, not the proposed 100/50/50
real-data experiment. All test weight updates used generated toy tensors.
Existing one-coin weights, raw archives and services remain untouched.

Subsequent authorized cohort preflight was attempted and stopped on a zero-output
sell in the second training coin. See [the blocker report](MULTICOIN_PREFLIGHT_2026-09-18.md).
No multi-coin training has run; candidate lists are frozen but eligibility validation
is incomplete.

## Epochs and stopping

There is no research-backed universal number of epochs for these data. A standard
method is validation-based early stopping: evaluate after complete training epochs,
retain the best validation checkpoint, and stop after a patience interval without
sufficient improvement. This selects training duration without using the test set.

References: [Deep Learning, regularization / early stopping](https://www.deeplearningbook.org/contents/regularization.html)
and [Keras EarlyStopping](https://keras.io/api/callbacks/early_stopping/).
These sources justify the method, not a particular setting for Alpha.

Proposed first-run settings: a 100-epoch safety maximum, patience of five full
epochs, and minimum validation cross-entropy improvement of 0.001. These are
engineering starting values, not established optima or a promise that training
needs 100 passes. They have NOT been applied to real data. `Settings` requires
the caller to supply max_epochs, patience and min_delta explicitly. A safety-cap
stop is distinguished from a validation-patience stop. Review learning curves;
early stopping itself does not prove the optimization or architecture is ideal.

Every epoch visits all training coins once in reproducibly shuffled coin order.
Each coin's swaps remain chronological. Learned and tracked context reset when
a new coin begins. Shared weights and Adam state persist across coins and epochs.

## Equal-coin training: important implementation choice

The old one-coin harness updated Adam once per chunk after dividing summed chunk
loss by that coin's target count. With different coin lengths, this still gives
busy coins more optimizer steps; merely multiplying the losses does not make
Adam dynamics equivalent to equal coin updates.

The new trainer accumulates each chunk's gradient of `sum(loss) / coin_valid_labels`,
detaches hidden state at chunk boundaries to keep gradient graphs bounded, and
makes **one Adam step at the end of each coin**. Clip the accumulated gradient
once per coin. Thus each coin supplies one mean-loss gradient/update per epoch,
regardless of swap or chunk count. Weights remain fixed while reading that coin.
This changes update cadence versus the earlier whole-coin harness; training speed
in epochs must not be compared naively. It implements equal objective weighting,
not a guarantee every coin's gradient norm or actual influence will be identical.

Chunking and preprocessing are reused from `trial.py` / `archive.py`, including
60-second chunks when that explicit config is supplied, complete transaction
boundaries, full observed histories, nine transforms and five-minute labels.
No architecture or feature changes, fitted scaler, or missing-value policies.

## Separation and validation

`Coin` describes metadata and a fresh chronological batch iterator. It does not
require materializing transaction datasets. `prepare_source` explicitly accepts
an existing verified `CoinSource`, FX rate and preprocessing config, applies the
opening gate, validates data, and returns that adapter. The caller must verify
causal FX provenance and log any opening-gate exclusions. Decoder/data errors
stop; only opening-gate exclusions return `None`.

`validate_splits` rejects duplicate mint IDs, empty splits and overlapping coverage.
The latest entire training coverage must end before the earliest validation start;
similarly for validation versus test. This conservative boundary protects against
12-hour histories and their labels crossing nominal date splits. Merely choosing
different graduation dates is not sufficient if observation periods overlap.

`Trainer.fit` uses training coins for gradients and training priors. Validation
runs in no-grad evaluation mode and selects the equal-coin mean cross-entropy.
All per-coin accuracy, cross-entropy, Brier scores and confusion matrices are saved;
aggregate metrics average coin metrics, not transaction counts.

The test split contributes only metadata checks during fitting. Its batch iterators
are not called. `evaluate_test_once(execute_evaluation=True)` evaluates the chosen
checkpoint and fixed training-prior baseline as a single final evaluation event;
the two predictors read the same held-out data separately without learning from it.
A persistent exclusive marker and in-memory flag prevent silently repeating that
event through the same run API. This is not protection against someone deliberately
creating a new experiment and reusing a test set; experimental discipline still matters.

The class prior averages each training coin's class proportions equally. Its most
likely class is the constant majority-choice baseline, while its full probability
vector is the probability baseline. A fixed 1e-12 floor avoids logarithms of zero.
No validation/test frequencies are used to fit either baseline.

## Checkpoints and execution boundary

`Trainer.fit(..., execute_training=True)` is required explicitly. No imports or
default CLI start data access or training. Output directory must be new. Best and
latest model weights are separate, with matching optimizer states; best model AND
optimizer are restored after fitting. Latest training state also records epoch and
coin-shuffle RNG state. An automatic resume loader has not been implemented.

This is the training core and a source adapter, not a silently selected corpus run.
Before a real run, freeze exact coin/date splits, verify daily FX and source coverage,
choose stopping settings, seed model initialization, and choose storage/lookup
strategy. Do not use the earlier smallest-shard diagnostic selection as the default
multi-coin sampling policy. The proposed nonrecurrent-model comparator and a full
corpus-selection CLI are not implemented by this change. No run-specific model
or production model has been created.

## Verification

```sh
.venv-rl/bin/python -m unittest alpha.gru.test_multicoin alpha.gru.test_overfit_section alpha.gru.test_setup alpha.gru.test_trial
```

Synthetic tests cover equal mean-gradient behavior for duplicated observations,
equal-coin prior fitting, per-coin context reset with persistent weights/Adam,
frozen evaluation, no optimizer step for a corrupted stream, split overlap guards,
explicit-execution gating, early stopping and restoration of best weights/Adam,
no test iterator access during fitting, and one-time explicit final evaluation.
