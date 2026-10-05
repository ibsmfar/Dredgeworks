# Gamma: $1,000 / 20-bar pilot

Separate authorized fixed-parameter run. One 20-bar summary including latest
completed bar; latest-bar and lifetime fields retained. Twenty features, no
5/10-bar contrasts, CUSUM, bands, or tuning. Same target and274 rounds.
Run `.venv-ml/bin/python -m alpha.gamma_1k20.pilot`; then `diagnose` and `compare`.
Output: `alpha/generated/gamma_1k_20bars_20261003_v1`.
Exact row/label/control alignment with first $1,000 Gamma is checked before fitting.
All raw cache hashes checked; no external/archive reads or reserved labels.
History missing until20 bars, but predictions permitted during warm-up.

Completed, verified: [report and graphs](../generated/gamma_1k_20bars_20261003_v1/REPORT.md).

Early-stopping-only follow-up: [report](../generated/gamma_1k20_earlystop_20261003_v1/REPORT.md). Earlier validation chooses64 rounds; all other settings/features unchanged.
