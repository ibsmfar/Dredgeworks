# Gamma: $10,000 bars, three-bar history

Authorized separate pilot. Run `.venv-ml/bin/python -m alpha.gamma_10k.pilot`.
Output: `alpha/generated/gamma_10k_3bars_20261003_v1`.

Retain original atomic gross-volume bars and all latest-bar/lifetime features;
replace both 5/10-bar windows and their contrasts with one three-bar window
including latest completed bar. Twenty inputs, explicit availability, no zero
imputation. Roughly $30,000 plus overshoots of history. Prediction allowed during
warm-up with missing historical summaries. Zero-duration rates remain missing.
Same coins, target +20% before -10% within 300 seconds, fixed 274 rounds and tree
parameters. No tree tuning, early stopping, replacement coins, disk reads, or
reserved evaluation labels. Prior outputs remain unchanged.

Compare the frozen transaction model at identical new origins; changing bar size
changes the evaluated population, so unpaired scores across Gamma runs are not a
causal improvement estimate. Report per-class metrics, probability quality,
construction coverage, and actual history durations, including zero-bar coins.

Completed and verified: [report and graphs](../generated/gamma_10k_3bars_20261003_v1/REPORT.md).

Controlled one-fit time-context comparison: [report](../generated/gamma_10k_time_control_20261003_v1/REPORT.md). Same rows, labels, weights, parameters, and 274 rounds; existing models untouched.
