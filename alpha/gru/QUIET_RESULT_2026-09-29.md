# Quiet-aware baseline comparison: complete

Implemented and tested the approved quiet updates, carried-forward targets and
80/20 active/quiet weighting. Ran fresh GRU and nonrecurrent MLP at fixed settings.
No cross-validation, hyperparameter search, trading or deployment. Original data,
nine-input code and all original weights remain intact.

## Previous performance, for context

Original GRU: 59.397% equal-coin test accuracy versus 59.311% constant baseline;
cross-entropy 1.19615 versus 1.24220. Zero correctly selected +20% predictions among
37,704 actual +20% scored observations. That run used the old 60-second endpoint
freshness cutoff and nine inputs. These numbers are NOT a like-for-like comparison
with the revised targets and eleven inputs below.

## What changed

See [the exact contract](QUIET_EXPERIMENT.md). Every real swap remains in context;
quiet updates occur every 60 seconds without swaps, with no duplicate tick when a
trade arrives at the same timestamp. Last observed positive execution price carries
forward; silence does not reset its age or fabricate trading volume. Two new
explicit inputs identify real trades versus quiet updates and positive-price age.
There are no ownership features.

Five-minute targets now use the held latest price at the deadline, without a
60-second freshness cutoff. Forecasts outside verified coverage stay ungraded.
Zero-output sells retain context but do not establish a zero price or a graded
real-trade origin. Quiet periods remain distinct from gaps in collection coverage.

Each coin's valid active targets share 80% of its loss weight and quiet targets
share 20%. Missing groups renormalize to the available group. One optimizer update
per coin; previous chunking and gradient clipping retained. A training coin has
no quiet targets; one evaluation coin has only one, receiving its full 20% quiet
allocation. That sensitivity is disclosed, not adjusted after evaluation.

## Data and verification

Same local chronological cohort: 100 train (Aug 4), 50 validation (Aug 8), 50 reused
evaluation coins (Aug 9), 2026. The original opening-buy gate and SOL-only membership
remain unchanged; all previously unscorable coins remain included and now have
targets. No new sampling or replacement coins.

| Split | Original swaps | Active targets | Quiet targets |
|---|---:|---:|---:|
| Train | 376,661 | 375,812 | 62,068 |
| Validation | 226,343 | 226,042 | 30,406 |
| Reused evaluation | 202,878 | 202,701 | 31,374 |

Source file hashes, record checksums, page chains, coverage, original decoded-swap
counts and digests checked. Decoded once per coin; numerical tensors only in RAM,
59,561,856 bytes. No feature database or additional raw copy. 48 tests passed,
including 12 new quiet-context/target/weighting/frozen-evaluation tests.

## Fixed training setup and duration

Fresh seed 7; Adam .001, clip 1, 60-second chunks capped at 2048 observations without
splitting a transaction. GRU: one layer, 32 hidden units, 4,485 parameters. MLP:
one ReLU hidden layer of 32 units, 549 parameters, same prepared inputs, no memory.
The models are not parameter-matched: any difference cannot be attributed solely
to recurrence. No model configuration was changed after seeing validation scores.

Prior stopping settings reused: maximum 100 epochs, patience five, significant
improvement .001 in equal-coin 80/20 validation CE. Best actual validation CE
checkpoint selected; no evaluation outcomes used for stopping.

| Model | Epochs completed | Selected epoch | Best validation CE |
|---|---:|---:|---:|
| GRU | 23 | 18 | 0.977279 |
| MLP | 15 | 10 | 1.037160 |

Total run wall time approximately 29.0 minutes including preparation and final
evaluation. GRU training/validation totaled 17.1 minutes (~44–50 seconds/epoch);
MLP totaled 2.8 minutes (~10.5–13 seconds/epoch). This is a measured initial cost
reference, not a prediction of a larger cross-validation/search workload.

## Results: exploratory reuse, NOT a new untouched test

All metrics below average coins equally. Weighted metrics apply 80/20 within
each coin. Lower CE and multiclass Brier are better.

| Model | Weighted CE | Weighted Brier | Weighted accuracy | Active CE | Active accuracy |
|---|---:|---:|---:|---:|---:|
| One fixed training prior | 1.32477 | .68185 | 45.22% | 1.34761 | 56.36% |
| Separate active/quiet training priors | 1.06646 | .52197 | 64.33% | 1.27779 | 56.36% |
| Nonrecurrent MLP | .98840 | .48005 | 67.13% | 1.18647 | 59.86% |
| GRU | .96811 | .47155 | 69.18% | 1.15943 | 62.43% |

GRU active CE is about 9.26% lower than the separate-prior baseline and 2.28% lower
than MLP; active accuracy is higher by 6.07 and 2.57 percentage points respectively.
GRU beats separate priors on active CE for 42/50 coins and MLP for 30/50. Weighted
CE wins occur on 45/50 and 27/50 respectively. These are descriptive counts, not
significance tests or independent observations.

Quiet accuracy is approximately 96.19% for GRU, MLP and the separate-prior baseline:
almost always choosing the flat bucket already does that well. Quiet CE is .20285
(GRU), .19612 (MLP), .22114 (separate priors). Quiet Brier is .08186, .07914, .07657
respectively; GRU does NOT beat the stronger baseline on every quiet-period metric.
Most of the useful comparison is therefore active-period discrimination, not high
quiet accuracy.

## Upside remains a major weakness

Among active origins, actual +20%-or-more outcomes: **37,878**. GRU selected this
bucket four times, three correctly: pooled recall **0.0079%**. The apparent 75%
precision is based on only four predictions and is not robust evidence. MLP selected
it zero times. GRU selected the +5%-to-20% bucket zero times. Improvements primarily
involve recognizing flat outcomes versus large declines, not reliably finding upside.

Active confusion counts, true rows / predicted columns, bucket order
`<-20%, [-20,-5)%, [-5,5)%, [5,20)%, >=20%`:

```
         0      1      2    3    4
0    82537    158    964    0    0
1    23931    509   4724    0    0
2    20305    575   9157    0    0
3    18591    370   3001    0    1
4    37199     25    651    0    3
```

These raw counts weight busy coins more; primary metrics above weight coins equally.
From the equal-coin active confusion matrix: macro-F1 .2640, balanced accuracy
28.99% (MLP .2267 / 25.29%; constant active class .1442 / 20.00%).

| Active class | Precision | Recall | F1 |
|---|---:|---:|---:|
| <-20% | 61.71% | 99.03% | .7604 |
| [-20,-5)% | 33.38% | .307% | .0061 |
| [-5,5)% | 69.65% | 45.43% | .5499 |
| [5,20)% | 0%* | 0% | 0 |
| >=20% | 72.37% | .191% | .0038 |

*Undefined precision when there are no predictions is reported as zero. Equal-coin
upside recall differs from pooled .0079% because rare correct predictions on quieter
coins receive more weight. Neither indicates broad upside detection. Overlapping
five-minute targets are not independent rallies or separate tradable opportunities.

## What this establishes, and what it does not

The revised machinery works on this cohort and learned predictors improve on
training-frequency baselines, including on active targets. The GRU slightly beats
this simple nonrecurrent comparator. That is evidence of some predictive learning
under this definition, not proof that recurrent memory is necessary or that an
actionable spot-long strategy exists.

The old test set has already informed discussion and is now reused experimentally.
There are only three graduation dates. No multiple-seed uncertainty analysis,
parameter-matched recurrence ablation, calibration study, CV, tuning, execution
simulation, fees, price impact or PnL assessment was performed. Carried-forward
marks can remain flat for a dead coin; they are not executable sale quotes.
The effects of new labels, quiet updates and weighting were not isolated separately.
Future tuned performance claims require new untouched dates/coins.

## Artifacts

Follow-up: [frozen upside-probability audit](PROBABILITY_AUDIT_2026-09-30.md)
examines ranking and calibration without changing these checkpoints. It finds
that the GRU's aggregate five-bucket advantage does not transfer to an overall
upside-probability advantage on the reused test cohort.

Run folder: `alpha/generated/quiet_20260929_v1/`.
`manifest.json` fixes settings, code hashes, source provenance and baseline priors;
`inspection.json` has per-coin counts/weights/digests. `gru/` and `mlp/` each contain
separate best/latest weights with optimizer state, validation histories and summaries.
`test_report.json` contains every model's per-coin active/quiet/weighted results;
`evaluation_started.json` records the single final evaluation event. Status complete.
