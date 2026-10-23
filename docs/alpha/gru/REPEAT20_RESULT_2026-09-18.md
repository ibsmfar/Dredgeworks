# Twenty additional passes on the same coin

CA: `2xaWURVLLg5MHRnXXTr3Tq7PMYukMx2RDZRDGSvkpump`

Completed 20 additional sequential training passes from the original trained
checkpoint: 21 lifetime passes in total. All settings, nine features, price rules,
31,674 swaps and 31,505 targets were unchanged. Rechecked the opening filter and
verified the decoded-stream digest against the original run. No other coin trained.

Accuracy means the most-probable five-minute bucket matched the actual bucket.
Probability loss is cross-entropy: lower is better. Every result below is a full
frozen-weight replay of the same training coin with recurrent context reset.

| Additional pass | Accuracy | Probability loss |
|---:|---:|---:|
| Starting checkpoint | 16.28% | 1.657964 |
| 1 | 16.07% | 1.635059 |
| 2 | 14.54% | 1.765414 |
| 3 | 17.18% | 1.782779 |
| 4 | 18.06% | 1.743725 |
| 5 | 18.34% | 1.709853 |
| 6 | 19.73% | 1.723550 |
| 7 | 20.49% | 1.698307 |
| 8 | 21.13% | 1.684024 |
| 9 | 21.61% | 1.664495 |
| 10 | 23.87% | 1.668819 |
| 11 | 23.49% | 1.631876 |
| 12 | 24.49% | 1.622433 |
| 13 | 22.89% | 1.591806 |
| 14 | 23.70% | 1.549561 |
| 15 | 23.96% | 1.529083 |
| 16 | 23.86% | 1.529192 |
| 17 | 24.64% | 1.520172 |
| 18 | 28.52% | 1.496027 |
| 19 | 24.90% | 1.480878 |
| 20 | 24.90% | 1.477254 |

Best probability loss: pass 20. Best accuracy: pass 18. These are different metrics;
better probability assignments need not change which bucket ranks first.
Brier error also improved from 0.819722 to 0.743869.

For context, always predicting the coin's most common bucket yields 30.80%
accuracy. Always supplying this coin's full empirical bucket distribution yields
1.555168 probability loss. Both baselines use this entire coin's observed labels;
they are descriptive in-sample comparisons, not live signals. Final probability
loss beats that constant distribution, while top-bucket accuracy remains below
the majority-class baseline. This is modest in-sample improvement, not evidence
of transferable forecasting or trading performance.

## Execution and reproducibility

The previous checkpoint did not include Adam state. We retained model weights,
initialized Adam once, and carried optimizer state through all 20 new passes.
Recurrent hidden state and tracked context restart for each full walkthrough;
weights do not restart. No hyperparameter tuning or extra passes were performed.

Prepared inputs/targets were retained in a bounded RAM-only cache (1,393,656 bytes)
after validation, avoiding repeated external-drive reads. No raw transaction copy
or database was created. Training plus evaluation loops totaled 93.1 seconds,
excluding source preparation. Each pass made 657 updates; 13,140 total new updates.

All 20 checkpoints, confusion matrices, Brier scores and before/after metrics are
saved. The original checkpoint remains untouched.

- [Per-pass detailed metrics](../../../alpha/generated/gru_trials/one_coin_20260918_repeat20/reports.json)
- [Run manifest](../../../alpha/generated/gru_trials/one_coin_20260918_repeat20/manifest.json)
- [Final / best probability-loss checkpoint](../../../alpha/generated/gru_trials/one_coin_20260918_repeat20/pass_20.pt)
- [Best accuracy checkpoint](../../../alpha/generated/gru_trials/one_coin_20260918_repeat20/pass_18.pt)
- [Final optimizer state](../../../alpha/generated/gru_trials/one_coin_20260918_repeat20/optimizer_final.pt)

Command used: `.venv-rl/bin/python -m alpha.gru.repeat_trial --execute-training`.
The runner refuses to overwrite this output directory. Further training requires
new authorization.
