# Gamma — atomic dollar-volume-bar LightGBM

Authorized October 3, 2026. Separate diagnostic pilot; original models preserved.

Run: `.venv-ml/bin/python -m alpha.gamma.pilot` from repository root.
Output: `alpha/generated/gamma_20261003_v1`.

$1,000 gross dollar threshold; aggregate all relevant swaps in each completed
transaction, retain overshoot, reset to zero. One prediction per completed bar;
no quiet/unfinished-bar predictions. Last 5/10 completed bars include latest bar;
contrast latest five versus preceding five. Retain coin age and actual durations.
Full lookbacks required; availability fractions distinguish missing context.
No Bollinger bands, CUSUM, dynamic barriers, or hyperparameter search.

Target unchanged: +20% before -10% within 300 real seconds; expiry negative.
Original transaction-end execution proxy label tape preserved for comparison.
All source JSONL hashes and cache marks must match. Only local caches are read.

Same 200/50/50/50 pilot coin splits, fixed 274 rounds and previous tree parameters.
All eligible bar rows, equal weight per represented coin; no quiet-row mixture or
1000-row cap. This explicit sampling change is part of the approach, not a pure
feature-only comparison. Coins without completed bars are reported, not replaced.
Earlier threshold cohort selects policies; later cohort never selects settings.
Previous transaction-corrected model is scored on identical bar-close moments.
No trading/deployment, archive modification, old-job restart, or reserved labels.

Diagnostic checks: atomic overshoot/reset, causal prefixes, absent/zero-time
history; source replay alignment; independent sklearn loss/confusion/F1 checks.
Saved plots show boosting-round loss, precision/recall, calibration, confusion,
probability distributions, bar construction, and training feature split gain.
No claim split importance establishes out-of-sample usefulness.

Pilot complete and verified: [report and figures](../generated/gamma_20261003_v1/REPORT.md).
Main findings: fewer represented coins, median ten-bar span just 18 seconds,
weak gain classification, and an overfitting signal. No tuned/promoted successor.
