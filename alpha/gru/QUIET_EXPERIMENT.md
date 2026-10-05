# Quiet-aware fixed baseline experiment, 2026-09-29

**Complete:** [results and limitations](QUIET_RESULT_2026-09-29.md).
GRU stopped at epoch 23 (best 18); MLP at 15 (best 10). Final evaluation completed.
No CV, hyperparameter search or trading. Do not restart this completed run.

Authorized: implement quiet observations, carried-forward five-minute labels and
80/20 within-coin weighting, test, run GRU plus nonrecurrent baseline. No CV,
hyperparameter search, trading, deployment or alteration of old weights/data.

## Frozen contract

`quiet.py` schema `alpha-quiet-v1-eleven-features`; legacy nine-input code unchanged.
Keep nine previous transformed inputs, append is_trade (0/1) and log1p(seconds
since last positive-price swap). Quiet buy_direction and amount are zero placeholders
distinguished by is_trade=0, not artificial sells or zero-size buys.

Retain each successful decoded swap. After 60 seconds without swaps, emit a quiet
update, then every further 60 seconds until the next swap or exclusive coverage end.
A swap at the scheduled tick time takes priority (no redundant tick at that time).
No ticks before the first valid price. Quiet updates do not mutate last-swap time,
price age, cumulative volume or high; age/duration advance. Reserve input during
silence is the last swap-observed reserve, not a claim of a new liquidity measurement.

Return target is last observed positive execution price at/before t+300 divided
by the origin price minus one. No freshness cutoff. Five buckets unchanged.
Only complete real transactions and quiet updates can be graded; internal swaps
remain context. Same-second endpoint uses the final ordered transaction. Positive
internal executions are available after their transaction completes. A zero-output
sell never creates a zero price or refreshes positive-price age and its real origin
remains masked. It does not prevent subsequent quiet forecasts from using the held
positive price. Forecast deadlines >= exclusive coverage end remain ungraded.
Complete local archive page chains and bounds required; gaps are errors, not silence.

Each coin contributes one Adam update from mean active loss * .8 + mean quiet loss
* .2. Within each group split weight equally over valid origins, not internal swaps.
If only one group has valid targets it receives weight 1. Equal total coin weight
retained. Predictions scored as weighted, active-only and quiet-only coin means.
Flat carried-forward targets describe observed-price changes, not executable profit.

## Fixed experiment

Original locally copied 100/50/50 coins unchanged, including formerly unscorable
coins. Prior test set has been inspected, so new evaluation is EXPLORATORY REUSE,
not untouched out-of-sample evidence. Both models train fresh with seed 7, Adam
.001, gradient clip 1, 60-second chunks capped at 2048 observations, complete
transaction boundaries. GRU 32 hidden units, one layer; comparator one 32-unit
ReLU hidden layer, no recurrent state, same 11 inputs/targets/weights/splits.
Different parameter counts mean this is a practical comparator, not a controlled
parameter-matched causal test of recurrence.

Old early stopping settings reused: max 100 epochs, patience 5, min_delta .001,
best weighted validation CE checkpoint. This is checkpoint selection at fixed
settings, NOT a hyperparameter search. Test never drives stopping or selection.
Baselines: fixed equal-coin 80/20 training prior; and stronger training-only separate
active/quiet priors (guards against attributing simple quiet-flat recognition to GRU).

Preparation decodes each coin once, preserves source digest, keeps only numerical
inputs/targets in RAM. Full copied raw SHA-256 and page checksums verified locally.
No new raw copy or feature database. Existing experiment files are preserved.

Run: `.venv-rl/bin/python -u -m alpha.gru.run_quiet --execute --output alpha/generated/quiet_20260929_v1`
Status, immutable run settings/code hashes, per-coin audit, separate best/latest
checkpoints and validation histories in that new directory. No automatic interrupted
run resume; inspect before restarting and never overwrite prior outputs.

## Verification and observed coverage

48 tests pass (36 legacy tests plus 12 quiet-aware checks): immutable historical
inputs when later outcomes change, exact clock ties, complete-transaction scoring,
coverage truncation, quiet-state semantics, held zero-output price age, 80/20 group
mass independent of counts, missing-group normalization, per-coin state resets,
one Adam step per coin, frozen evaluation, and conditional constant baselines.

Prepared once from local records: train 375,812 active / 62,068 quiet targets;
validation 226,042 / 30,406; reused evaluation 202,701 / 31,374. Original swap counts
and digests match all 200 coins. Prepared tensors total 59,561,856 bytes. One training
coin has no quiet targets (all weight goes to active). A test coin has just one quiet
target; under the agreed rule it receives that coin's entire 20% quiet mass. This
is disclosed without retrospectively changing weighting after seeing outcomes.

These are coverage numbers; final performance is in the linked result report.
