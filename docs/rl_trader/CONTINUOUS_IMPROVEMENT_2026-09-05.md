# Continuous evidence-led RL improvement

STOPPED BY USER September5,2026. Continuous mandate revoked. Do not run further
diagnostics, comparisons, training or automatic iterations without a new request.
Recurring monitor paused. E04 finished naturally before stop; final comparison
has not been run. Preserve all artifacts. Live collection deliberately left running.

Current ledger: data/rl_diagnostics/continuous_improvement_v1/RESEARCH_LEDGER.md.
At September5 19:00UTC, E01 and E02 complete and not promoted (opposite seed effects).
Final reports: data/rl_diagnostics/entry_sampling_v1/SUMMARY.md and E02 report below.
Current work: D03b/c complete; five-second pooling did not solve synthetic memory.
D04/E03 complete; fastertarget cadence shelved for mixedseed evidence.
Current D06/D07/D07b complete: positivepaths present, coverage improves at4000updates.
Current E04loss smoothing screen RUNNING session38816; status e04_loss_smoothing/status.json.
D08 fixedgrid supports calibration improvement; E04 tests marketlearning, not yet edge.
D05 closed without execution changes; repeated smallfills not supported as maincause.
Do not relaunch E01/E02. E02 final report is e02_return_tail/SUMMARY.md in ledger directory.

User authorization: September 5, 2026. Continue investigating multiple model
facets with brief tests; escalate promising evidence, shelve unsupported ideas,
and move to a different facet. This supersedes the old instruction to stop after
the four entry-sampling runs, but does not change that running experiment.

## Immediate work

Finish E04 registered1000update pairedruns unchanged; preserve livecollector and defaults.
Preserve original baseline, live collector, source hashes and all splits. No deployment.

## Iteration contract

Before each experiment, append a dated entry to a research ledger in a new
data/rl_diagnostics/continuous_improvement_v1 directory. Record the observed
problem, causal hypothesis, one proposed change, falsification criterion, exact
datasets and hashes, seeds, compute budget, primary metric, downside guardrails,
and what would justify escalation. Record every failed and inconclusive test.
Use unique output directories; never overwrite evidence or modify active code.

Start with a cheap deterministic/unit or controlled-learning diagnostic when
possible. For training screens, default to a matched baseline/treatment pair at
1000 updates per run on the same two seeds and TRAIN/reused DEVELOPMENT. Fix
the budget before launch; report wall time. A short negative test is evidence
against this implementation/budget, not proof the idea or market has no edge.
Do not rerun many seeds until one looks good, select best checkpoints, or stop
early because interim returns look favorable.

Escalate only when the intended mechanism changes as predicted and paired
development mean log return improves across both screening seeds without an
unexplained deterioration in catastrophic loss. Treat small/noisy differences
as inconclusive, not established gains. Confirmation defaults to matched
4000-update runs at three predeclared seeds, including a new seed. The current
four-run experiment already serves as a longer two-seed test; do not mechanically
repeat it at1000 updates. Document any justified budget departure before running.

Examine per-coin returns, median, drawdowns, losses beyond50%/90%, exposure,
entry timing, fills/turnover, remaining inventory and winner concentration.
Report sensitivity excluding largest winners, not as an objective to eliminate
right-skew payoffs. Compare to flat and simple fixed-exposure references. A gain
caused solely by less exposure is risk reduction, not automatically better timing.
Mean log return is not a verified chronological shared-bankroll result. Likewise,
marked inventory is not realized cash. Never silently conflate these quantities.

Do not promote on reused development alone. Once a candidate passes confirmation,
freeze it and its evaluation plan before opening a genuinely untouched later
chronological cohort from available/live-collected data. Do not call fresh64 or
previously inspected TEST28 fresh evidence. Log every evaluation population's
exposure to research decisions. Do not repeatedly tune against a confirmation
set; if insufficient unseen data exists, continue other diagnostics or await
collection and report that limitation. No promise of profitability.

## Evidence-ranked facets, not a mandatory hyperparameter sweep

1. Early decision sampling: finish the current experiment.
2. Feature saturation: test compressing extremes without making +5% and +50%
   indistinguishable; train-only normalization and causal transform parity.
3. Recurrent memory: controlled tasks requiring remembered information; audit
   burn-in, hidden-state reconstruction, truncation and full-history equivalence.
4. Exploration/replay: coherent alternatives, state/action coverage and rare
   campaign sampling with explicit distribution correction where appropriate.
5. Value learning: Q calibration, bootstrap errors, overestimation, terminal
   boundaries and delayed credit. Diagnose before changing learning targets.
6. Evaluation/data assumptions: causal feature availability, missingness versus
   inactivity, campaign starts/ends, natural frequencies, sizing and simple cost
   sensitivity. Do not reopen an elaborate pool simulator detour.

Choose the next facet from observed evidence. One isolated change at a time;
combine only separately supported changes with an explicit interaction test.
Keep the log-growth objective and paper-only long/no-leverage action space.
Reward redesign, live deployment, paid GPU rental, destructive data edits or a
materially different project require user direction. Prefer existing local data
and M1 compute; do not initiate unrelated bulk acquisition under this mandate.

## Persistence and communication

Use the existing five-minute heartbeat. Check exact processes, progress, disk,
memory and collector; triage narrowly. Do useful analysis between runs rather
than merely polling. Continue the loop without asking permission for every
in-scope test. Send concise findings at completed comparisons, genuine failures,
or required decisions; stay quiet on unchanged healthy progress.
Maintain current phase and next action in this handoff and the research ledger.
If the evidence-backed queue is exhausted, write an honest synthesis and pause
for direction instead of manufacturing endless variants. Pause on a genuine
external blocker; preserve running collection where safe. Never treat dwindling
budget or disappointing returns as evidence of success.
