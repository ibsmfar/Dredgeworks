# Ten-minute model: 500 additional sequential passes

Completed exactly 500 additional training passes (604 lifetime passes on this
ten-minute model), with no time cutoff or early stopping. Same 5,139 swaps, same
five-minute targets, architecture, nine input transforms, Adam learning rate
0.001, gradient clipping 1.0, and one full-section update per pass. Hidden state
resets every pass. Each update is followed by frozen same-section evaluation.

Coin: `2xaWURVLLg5MHRnXXTr3Tq7PMYukMx2RDZRDGSvkpump`.

Continued from the previous run's final pass-104 weights, NOT fresh weights or
the eight-second model. Feature/target hashes and original decoded-source digest
matched. Loading and replaying the starting checkpoint reproduced its previous
loss exactly within the asserted tolerance. Prior weights remained untouched.

**Optimizer caveat:** the prior ten-minute checkpoint lacked Adam state. Adam
was therefore initialized once at continuation start, as disclosed before the
run, then retained throughout all 500 updates. Thus this is a weight continuation,
not an exact uninterrupted Adam trajectory from the original initialization.
Optimizer state is now saved alongside continuation checkpoints.

## Results

| Additional pass | Accuracy | Cross-entropy |
|---:|---:|---:|
| Start | 57.87% | 1.158634 |
| 25 | 62.91% | 1.022917 |
| 50 | 63.05% | 0.967119 |
| 75 | 65.40% | 0.881165 |
| 100 | 67.97% | 0.812069 |
| 125 | 69.64% | 0.753779 |
| 150 | 77.66% | 0.624524 |
| 175 | 77.76% | 0.611944 |
| 200 | 71.18% | 0.823574 |
| 225 | 81.51% | 0.506384 |
| 250 | 81.73% | 0.479398 |
| 275 | 82.90% | 0.458206 |
| 300 | 84.10% | 0.434206 |
| 325 | 82.14% | 0.462136 |
| 350 | 85.07% | 0.408958 |
| 375 | 86.42% | 0.379708 |
| 400 | 83.65% | 0.446429 |
| 425 | 83.97% | 0.389437 |
| 450 | 85.41% | 0.372909 |
| 475 | 87.10% | 0.345254 |
| 500 | 85.13% | 0.375344 |

Best accuracy: 87.10% at additional pass 475 (total pass 579).
Best probability loss: 0.342816 at additional pass 446 (total pass 550),
with accuracy 87.00%. Final Brier error: 0.203597, versus 0.557789 at continuation
start. Always choosing the section's most common bucket gives 36.84% accuracy.

Final correctly classified examples by true bucket, in bucket order 0–4:
1,487/1,487; 420/568; 357/650; 324/541; 1,787/1,893.
The model now selects and correctly classifies examples in all five buckets,
unlike the earlier extreme-buckets-only result. The middle buckets remain harder.

## Interpretation

The previous roughly 60% result was not the model's ceiling on this section.
Further optimization substantially improved same-section fitting, including the
previously unlearned middle classes. It did not reach near-perfect memorization.
The trajectory contains regressions between updates; neither the final checkpoint
nor every later pass is automatically best. The result does not isolate the effect
of additional updates from the disclosed Adam restart or establish an optimal
learning rate, convergence, unseen-coin performance, or trading profitability.

The run took 819.9 seconds (13.7 minutes), excluding archive preparation. Only
prepared numeric inputs were cached in RAM, not a raw-data copy or new database.
Twenty-two synthetic tests passed before execution. After execution, verified
500 history entries, 500 Adam steps, and successful reloads of final, best-loss,
and best-accuracy checkpoints. No further training was performed.

## Artifacts

All under `alpha/generated/gru_trials/one_coin_20260918_ten_minute_plus500/`:

- [Manifest](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_plus500/manifest.json)
- [Every-pass metrics and confusion matrices](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_plus500/history.json)
- [Best accuracy weights](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_plus500/best_accuracy.pt)
- [Best probability-loss weights](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_plus500/best_loss.pt)
- [Final weights](../../../alpha/generated/gru_trials/one_coin_20260918_ten_minute_plus500/final.pt)

Matching optimizer states are `best_accuracy_optimizer.pt`,
`best_loss_optimizer.pt`, and `final_optimizer.pt`. Manifest best-pass indices
identify their corresponding points. All earlier checkpoints remain preserved.

Command: `.venv-rl/bin/python -m alpha.gru.continue_ten_minutes --execute-training`.
The output directory cannot be silently overwritten. New experiments require
separate authorization.
