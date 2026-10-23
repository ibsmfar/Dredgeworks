# First ten continuous minutes: fresh-weight overfit diagnostic

Coin: `2xaWURVLLg5MHRnXXTr3Tq7PMYukMx2RDZRDGSvkpump`.

Used all **5,139 swaps** in [graduation, graduation + 600 seconds), timestamps
1785897400 through 1785897999. No swap-count cap, no outcome-based selection,
no omitted quiet intervals, and no missing preceding context: the section starts
at graduation. All 5,139 transaction-final targets were available under the
existing five-minute/staleness rules. Later price observations supply targets
through approximately minute 15, never model inputs for this ten-minute section.

Fresh seed-7 GRU, 32 hidden values, nine unchanged feature transforms, Adam 0.001,
gradient clipping 1.0. One mean-loss update over the entire connected sequence per
pass; no internal hidden-state detachment. Reset context each pass, frozen replay
after each update. No previous checkpoint loaded or overwritten.

Same stopping limits as the small diagnostic: 2,000 passes, 180 training seconds,
or ten consecutive evaluations with accuracy >=99% and cross-entropy <=0.05.
The time limit was checked after complete passes; stopped after 104 passes in
181.7 seconds, not because convergence was established. Consequently this is not
an equal-pass comparison against the 483-pass small-section diagnostic.

| Pass | Accuracy | Cross-entropy (lower is better) |
|---:|---:|---:|
| Fresh model | 12.65% | 1.633852 |
| 1 | 12.65% | 1.613936 |
| 25 | 36.84% | 1.459006 |
| 50 | 39.13% | 1.432113 |
| 75 | 51.45% | 1.387218 |
| 100 | 62.23% | 1.154834 |
| 103 | 62.17% | 1.115372 |
| 104 (final) | 57.87% | 1.158634 |

Best accuracy: pass 100. Best probability loss: pass 103, preserved as `best.pt`.
Final weights are separately preserved as `final.pt`. Best-accuracy weights were
not separately saved; that pass's metrics are retained. Final Brier score was
0.557789, down from 0.813823 at initialization.

All five buckets are present: counts 1,487 / 568 / 650 / 541 / 1,893, in bucket
order 0–4. Majority-class accuracy is 36.84%; the constant empirical probability
distribution's loss is 1.468658. These are in-sample descriptive baselines.

Important limitation: at both the best-loss and final evaluations, top-choice
predictions used only buckets 0 and 4. The model has not learned to classify the
middle three buckets correctly. Nonzero probabilities for those buckets are not
the same as choosing them as most likely. Improvements are real in-sample but
partial, unstable between some passes, and nowhere near the stopping criterion.

This supports learning beyond the eight-second diagnostic but does not establish
memorization of ten minutes, transferability, trading profitability, or a cause
for the whole-coin difficulty. Longer-sequence compute cost and differing numbers
of passes preclude a simple comparison with the earlier small test. No additional
passes or hyperparameter changes were run after the time limit.

## Validation and artifacts

Twenty-two automated tests passed, including a ten-minute selection test that
retains more than 512 observations, honors the exact exclusive endpoint, and
preserves the existing transaction boundaries. Original full-coin source digest
was checked; original checkpoint hash remained unchanged. Prepared tensors lived
only in RAM; no raw archive copies or transaction database were created.

- [Manifest](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_overfit/manifest.json)
- [All 104 pass metrics and confusion matrices](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_overfit/history.json)
- [Best probability-loss weights](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_overfit/best.pt)
- [Final weights](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_overfit/final.pt)

Command: `.venv-rl/bin/python -m alpha.gru.overfit_section --execute-training --ten-minutes`.
