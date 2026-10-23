# Alpha first multi-coin result — September 18, 2026

## Conclusion

Completed cohort validation, fresh training, validation checkpoint selection and
one final held-out evaluation. There is modest probability-score improvement over
the constant training-prior baseline, but the highest-probability bucket is almost
always the largest decline. This is NOT a validated trading strategy, proof that
sequence memory adds value, or evidence of profitability.

## Frozen cohort and coverage

Chronological first eligible SOL-quoted coins on the frozen dates; full observed
12-hour histories, not selected activity windows. Whole-history coverage does not
overlap between splits. Earlier exploratory work used August 4–7; validation/test
dates were August 8/9. This is only three graduation dates, not broad date robustness.

| Split | Graduation date | Coins / scorable | Swaps | Valid targets |
|---|---|---:|---:|---:|
| Training | Aug 4, 2026 | 100 / 97 | 376,661 | 359,638 |
| Validation | Aug 8, 2026 | 50 / 49 | 226,343 | 219,770 |
| Test | Aug 9, 2026 | 50 / 50 | 202,878 | 199,049 |

Total 805,882 swaps. Opening-buy >=100 SOL exclusions: 39 / 11 / 12 respectively.
Unsupported non-SOL quote exclusions: 6 / 1 / 1. No exclusions based on future
returns, crashes, or lack of activity. Four zero-target coins retain cohort slots.

Targets remain rolling five-minute fee-exclusive execution-price returns, scored
only at completed transactions. Endpoint uses last positive transaction-end price
at/before the deadline, at most 60 seconds old. Other rows retain context but have
masked targets. Consequently scores are conditional on observable sufficiently
fresh endpoints; silence/illiquidity is not assigned a fabricated return. Valid
target totals are NOT independent observations: their horizons overlap heavily.

## Training

Fresh seed 7; no weights from earlier overfitting experiments. Nine features,
one GRU layer with 32 hidden units, five output buckets. Fixed previously agreed
transforms and daily causal SOL/USD conversion; no newly fitted scaler.
Adam learning rate .001; one mean-loss gradient/update per scorable coin per epoch,
gradient clipping 1. Coin order shuffled reproducibly, swaps chronological, context
reset between coins. Context carries across chunks but backpropagation truncates
at 60-second / 2,048-swap complete-transaction chunks.

Stopped after 14 epochs for five epochs without sufficient validation CE improvement
(minimum .001; safety cap 100). Best checkpoint: epoch 9, selected ONLY by validation
cross-entropy, not accuracy or test performance. Training-prior distribution is
equal-coin class frequency from the 97 scorable training coins.

| Epoch | Validation CE | Validation accuracy |
|---:|---:|---:|
| 1 | 1.34209 | 53.278% |
| 6 | 1.30758 | 53.363% |
| 9 (selected) | 1.30398 | 53.606% |
| 12 | 1.32833 | 54.986% |
| 14 (stopped) | 1.31228 | 55.134% |

Accuracy improving later does not override the preselected probability-quality
objective. Online training CE went from 1.42270 in epoch 1 to 1.24998 in epoch 14;
these are during-update training scores, not a frozen replay of the selected model.

## Held-out results (each coin weighted equally)

| Metric | Selected GRU | Constant training-prior baseline |
|---|---:|---:|
| Cross-entropy, lower better | 1.19615 | 1.24220 |
| Multiclass Brier score, lower better | 0.58517 | 0.61087 |
| Most-likely-bucket accuracy | 59.397% | 59.311% |

CE improves about 3.71%, Brier about 4.21%; accuracy gains only 0.086 percentage
points. Per-coin CE beats baseline on 35/50 test coins. Validation baseline CE was
1.33385 versus GRU 1.30398. These improvements do not establish calibration or
confidence reliability; no reliability diagram or trading policy was evaluated.

Equal-coin class mix (%):

| Split | <-20% | [-20,-5)% | [-5,5)% | [5,20)% | >=20% |
|---|---:|---:|---:|---:|---:|
| Train | 53.05 | 12.91 | 10.28 | 8.16 | 15.59 |
| Validation | 53.36 | 10.78 | 9.89 | 10.40 | 15.58 |
| Test | 59.31 | 10.23 | 10.11 | 7.52 | 12.83 |

The baseline always chooses the first bucket as its most likely class. GRU assigns
different probability vectors, explaining improved CE/Brier even though argmax
predictions scarcely change. Using an equal-coin-weighted confusion matrix, GRU
balanced accuracy is 20.17% (baseline 20.00%), macro-F1 .15249 (.14892 baseline).

Per-class precision / recall / F1 from that equal-coin-weighted confusion matrix:

| Class | Precision | Recall | F1 |
|---|---:|---:|---:|
| <-20% | 59.41% | 99.997% | .74534 |
| [-20,-5)% | 16.37% | 0.080% | .00159 |
| [-5,5)% | 75.67% | 0.784% | .01552 |
| [5,20)% | 0%* | 0% | 0 |
| >=20% | 0% | 0% | 0 |

*No predictions in this class; undefined precision is reported as zero. Good
precision on the narrow flat class covers very few cases and is not broad skill.

Raw confusion counts below are diagnostic, NOT the equal-coin aggregate. Rows are
actual classes and columns predicted classes, in the order above:

```
             0       1      2      3      4
0        82860       6      1      0      0
1        28519     118     13      0      0
2        27626     345     73      0      0
3        21708      72      3      0      1
4        37692      12      0      0      0
```

## Adjustments and engineering findings

- Zero-output sells: retain directional/time/reserve context, carry previous
  positive price only for feature continuity, no fresh price timestamp or forecast
  origin. Found 6 / 3 / 1 unpriced transaction ends. No zero-price logarithms.
- Non-SOL pools: logged as unsupported for this SOL/FX pipeline, not converted
  with invented rates. This limits the universe supported by this experiment.
- No valid targets: retain coin and process observations; no optimizer update,
  no fabricated metric; means/prior use scorable coins only, explicitly counted.
- Fixed JSON integer-key/string-key audit comparison. Genuine differences still
  reject preparation. Bug stopped preparation before any model updates.
- Preparation was unnecessarily repetitive: cohort inspection then two decoding
  passes per coin during preparation. No raw transaction database or copied raw
  corpus; prepared numeric tensors totaled 35,458,808 bytes in RAM. Later training
  reused RAM tensors rather than decoding again each epoch. This is an optimization
  opportunity, not a reason to weaken checks. All 36 regression tests passed.
- Background continuation and exclusive training lock prevented duplicate jobs;
  all historical failed attempts remain in logs. Raw data, old weights, services
  and live trading configuration remain untouched.

## Limitations and next decision

No execution policy, transaction costs, executable fills, position sizing, PnL or
calibrated entry confidence was tested. No nonrecurrent learned comparator yet;
sequence usefulness remains unproven. Hyperparameters were starting settings, not
an optimization search. Only 50 test coins from one date; no uncertainty interval
or runner-exclusion sensitivity supports broader claims. Test has now been used:
do not tune to these results and call a repeat evaluation fresh out-of-sample.

The next diagnostic should distinguish simple feature information from useful
sequence memory using training/validation data and a nonrecurrent comparator,
with a new untouched test cohort reserved for subsequent model decisions. That
is a proposal only; no additional experiment was started.

## Source artifacts

- `alpha/generated/multicoin_100_50_50_preflight_v2/status.json`: exact cohort,
  exclusions, FX provenance, per-coin input/label inspection and raw digests.
- `alpha/generated/multicoin_100_50_50_run_v1/training/manifest.json`: settings,
  code hashes, coin metadata, selected epoch, baseline prior and final-test marker.
- Same directory: `history.json`, `test_report.json`, `best.pt`, `best_optimizer.pt`,
  `latest.pt`, `latest_training_state.pt`. Best and latest weights are different.
- Run root: `inspection.json`, `validation_prior.json`, `continuous.log`,
  `preflight.log`, `status.json`. Final test was evaluated once, no post-test tuning.
