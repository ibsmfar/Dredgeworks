# Short-section memorization diagnostic

Fresh weights; existing model checkpoints untouched. Same coin:
`2xaWURVLLg5MHRnXXTr3Tq7PMYukMx2RDZRDGSvkpump`.

## Result

The mixed-outcome diagnostic reached **127/128 correct (99.22%)** after 483
passes, with probability loss falling from 1.486355 to 0.048552. It met the
predeclared requirement of at least 99% accuracy and at most 0.05 cross-entropy
for ten consecutive passes. Training and evaluation took 11.7 seconds, excluding
archive preparation. One update per pass.

| Pass | Frozen replay accuracy | Cross-entropy |
|---:|---:|---:|
| Fresh model | 0.00% | 1.486355 |
| 100 | 92.97% | 0.255270 |
| 200 | 92.97% | 0.140978 |
| 300 | 98.44% | 0.079653 |
| 400 | 98.44% | 0.065489 |
| 483 | 99.22% | 0.048552 |

## Section and safeguards

The initial outcome-blind choice was the first minute capped at 512 swaps. The
cap covered 39 seconds and all 512 labels were bucket 4. That run reached 100%
accuracy and 0.031981 loss at pass 61, but only demonstrates learning a constant
class. It is preserved and explicitly not treated as a meaningful discrimination test.

The second, useful section comprises 128 consecutive complete transactions,
64 before and 64 starting at the first target-bucket change. This deliberately
uses outcomes to construct a memorization diagnostic, NOT a validation sample.
It spans seconds 41–49 after graduation (epochs 1785897441–1785897449).
All 530 preceding swaps are replayed with current weights before every training
pass and evaluation, preserving causal preceding context. No later swaps become
inputs. Later prices are used only for the existing five-minute labels.

There are 119 bucket-4 labels and nine bucket-3 labels. Always choosing bucket 4
scores 92.97%. At completion, all 119 bucket-4 labels and eight of nine bucket-3
labels are correct. Therefore 99.22% is not merely majority-class guessing.
The narrow two-class section is still substantially easier than the whole coin.

## What changed relative to whole-coin training

Same nine transforms, GRU architecture, seed 7, Adam learning rate 0.001,
gradient clip 1, five-minute labels and 60-second endpoint-staleness rule.
Each diagnostic starts from fresh random model weights and fresh Adam.

The prefix is replayed without gradients, its hidden state detached, and then
the entire selected section is trained with one mean-loss update. There is no
detach inside the selected section. Both training and evaluation reconstruct the
preceding hidden state under current weights each pass. The whole-coin trial
instead made many chronological chunk updates and carried its changing hidden
state onward. Number of updates, repeated exposure, loss normalization and
sequence length differ, so this is not an isolated experiment on chunk length.

Conclusion: the network can nearly memorize a small, nonconstant portion of this
coin. This supports basic learning capability but does not prove all code and
labels correct, establish long-range learning, isolate the full-coin bottleneck,
or demonstrate transferable predictive power. No broader training was performed.

## Artifacts

- [Mixed-section manifest](../../../alpha/generated/gru_trials/one_coin_20260918_mixed_overfit/manifest.json)
- [Every-pass metrics](../../../alpha/generated/gru_trials/one_coin_20260918_mixed_overfit/history.json)
- [Final checkpoint](../../../alpha/generated/gru_trials/one_coin_20260918_mixed_overfit/final.pt)
- [Best-loss checkpoint](../../../alpha/generated/gru_trials/one_coin_20260918_mixed_overfit/best.pt)
- [Initial single-class diagnostic](../../../alpha/generated/gru_trials/one_coin_20260918_prefix_overfit/manifest.json)

Twenty-one automated tests passed, including a new synthetic check that the
section is contiguous, warmup includes exactly its preceding observations, and
warmup-plus-section inference matches uninterrupted inference. Original decoded
stream digest and original checkpoint hash were checked. No raw archive, legacy
service, or existing weights were modified.
