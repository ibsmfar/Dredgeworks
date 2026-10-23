# Current frozen checkpoint

This is the research subdirectory of the [top-level Zeta project](../README.md). New live-engine work belongs in `../execution/`; historical research modules are not live launchers.

[Small live pilot decisions and required execution measurements](../../docs/zeta/research/LIVE_PILOT_PLAN_2026-10-05.md): $0.50 entries, $10 trading bankroll, $5 committed-capital cap, separate $5 fee budget. Full trading-bankroll loss accepted with notification; implementation/live launch not established.

**Current model: tuned Zeta,550rounds,cutoff .3391516388651443.**

[Thorough reconstruction guide](../frozen/zeta_20261004_v1/RECONSTRUCTION.md) · [Machine-readable identity](FROZEN_CURRENT.json). The3.4GB local snapshot includes prepared datasets, source, exact models, environment inventories and checksummed evidence. Historical sections below describe prior stages; BASELINE.json names the old200coin baseline, not the current model. No live deployment.

# Zeta

Zeta names the frozen **transaction-corrected time-context barrier model** from
`../generated/barrier_history_20261002_v1/transaction.txt`.
It does not rename/move that artifact or replace it with Gamma.

Target: +20% before -10% within300s. Original selected cutoff .3873603373740043.
Reference active equal-coin-weighted precision50.24%, recall45.43%, F1 .4771.
Pooled-row metrics differ:40.61%,21.18%,.2784. Both populations must be labeled.
No profitability claim or model deployment.

[Research and staged improvement plan](../../docs/zeta/research/RESEARCH_2026-10-03.md).
[Read-only audit](../generated/zeta_research_20261003/audit.json).

Current status: research completed; no Zeta refit, feature addition, threshold
change, archive access, or reserved evaluation during this task. Gamma is paused
as a research direction; its artifacts remain intact. Proposed experiments are
not implemented or claimed effective.

Reproduce audit from repository root: `.venv-ml/bin/python -m alpha.zeta.audit`.

## Simple signal check — October 3

Authorized top-100 versus random diagnostic completed without refitting:
[report](../generated/zeta_random_baseline_20261003_v1/REPORT.md).
Frozen Zeta selects 45/100 successes on Aug25–26 versus random mean23.0,
and39/100 on Aug27–28 versus19.3. Random central95% ranges16–31 and12–26;
none of1,000 random repetitions per block matched Zeta. All picks >300s apart
within a coin, active-only raw counts. This supports ranking signal on exposed
validation, not fresh-test confirmation, profitability, or an executable top100
live policy. No reserved labels, training, parameter or cutoff selection.
Source: `random_baseline.py`; protocol, individual picks, and plot saved.

## Authorized scaling run — October 3

[Scaling protocol](../../docs/zeta/research/SCALE_PLAN_2026-10-03.md): nested200/1000/5000 training coins,
500 cutoff-selection and1000 later evaluation coins excluding the previous400
validation coins. Equal-coin evaluation is the standard; do not replace headline
metrics with raw-row weighting. Current frozen24 features and274 rounds remain.
Run `alpha/generated/zeta_scale_20261003_v1`; module `alpha.zeta.scale supervisor`.
Health evidence: `.venv-ml/bin/python -m alpha.zeta.scale_health`.
Ten-minute heartbeat active. No feature or hyperparameter sweep.

October 4 descriptive strategy replays (frozen 5,000-coin baseline, tuning untouched):
[one position per coin](../generated/zeta_position_replay_20261004_v1/REPORT.md)
and [$1 per yes with $100 global acquisition-cost cap](../generated/zeta_capped_replay_20261004_v1/REPORT.md).
Next-transaction entry and observed crossing/late-timeout exit proxies; equal-coin trade means +3.94% and +2.48%, respectively. No executable-fill, fee, or market-impact model; capped replay is not a $100 initial-bankroll simulation. Dollar P&L is reported separately from equal-coin performance. No model or cutoff changes.

Adaptive tuning finished: [25-figure report](../generated/zeta_tune_20261004_v1/REPORT.md). Active equal-coin P48.41/R60.17/F1.5366; reused benchmark and confirmation limitation documented in report.

[Fresh reserved-day evaluation](../generated/zeta_unseen_20261004_v1/REPORT.md): equal-coin P48.27/R62.34/F1.5441, verified on1,000 new coins. Aug30–Sep2 is now exposed.

[Fresh-cohort tuned capped replay](../generated/zeta_unseen_replay_20261004_v1/REPORT.md): timestamp-ordered shared100dollarcap,1dollarperyes. Full and extreme-coin sensitivity retained separately; not executed returns. Separate from frozen checkpoint.

[200-dollar cap sensitivity](../generated/zeta_unseen_replay_20261004_v1/cap200/REPORT.md):1-dollar entries, gross8924.33after flagged-coin ledger removal; same chronology/candidateprice assumptions.

[100-dollar bankroll replay and graph](../generated/zeta_unseen_replay_20261004_v1/bankroll100/REPORT.md): cash-funded1dollarentries,100dollarcap; nozero-cash event,minimumcash9.60. Retrospective flaggedcoinexcluded fullrerun ends7460.36cashplus30committedcost; noexecutionclaim.
