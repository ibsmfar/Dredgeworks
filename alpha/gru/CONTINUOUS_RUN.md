# Authorized continuous experiment — September 18, 2026

**COMPLETE. Do not resume or launch another run.** Finished 14 epochs, selected
epoch 9 by validation, evaluated held-out test once. See
[full results](MULTICOIN_RESULT_2026-09-18.md). No trading/deployment occurred.

User authorized cohort checks, training and discretionary edge-case triage while away.
No trading, deployment, raw deletion, legacy changes or outcome-based selection.
Heartbeat ID: `alpha-cohort-training-continuation` (30 minutes, current thread).

Frozen candidates: `alpha/generated/multicoin_100_50_50_preflight_v1/frozen_candidates.json`.
Current preflight: `alpha/generated/multicoin_100_50_50_preflight_v2/status.json`.
Current run: `alpha/generated/multicoin_100_50_50_run_v1/`.
Check active processes AND status before starting anything. Never duplicate jobs.

Initial active jobs: preflight PID 91134 (tool session 56940), detached continuation
PID 91564. Continuation waits for preflight exit, then starts training only if passed.
Log: `alpha/generated/multicoin_100_50_50_run_v1/continuous.log`.
PIDs are historical launch identifiers: verify current command lines before acting.
If preflight fails, continuation exits without training; triage, resume preflight,
then restart continuation with the new preflight PID or launch trainer after passing.
All 33 synthetic regression tests passed after progress reporting changes.

1. `.venv-rl/bin/python -m alpha.gru.cohort_preflight --execute-preflight`
   resumes v2 metadata; reuses verified archive offsets, frozen candidate order.
   Only agreed >=100 SOL opening gate excludes coins so far. Diagnose other errors.
   Zero-output sells retain context but are not price marks or forecast origins;
   see ZERO_OUTPUT_POLICY.md. Existing v1 blocked report remains historical.
2. Once passed, `.venv-rl/bin/python -m alpha.gru.run_multicoin --execute-training`.
   Fresh seed 7, nine inputs, 32 hidden units, 100-epoch cap, validation CE patience
   5 with minimum improvement .001, Adam .001; one mean-loss update per coin.
   Prepared tensors only in RAM, cap 2 GiB; no copied raw transactions/database.
   Held-out data may be integrity-checked before fitting but never update weights.
   Training directory must be new; exclusive run lock prevents duplicate runs.
   Persistent progress, checkpoints, history, matching optimizer states and test
   report live in run directory. Automatic mid-epoch resume is NOT implemented:
   inspect and implement safe continuation if interrupted, do not overwrite.
3. Final test once on best validation checkpoint, compared with equal-coin training
   class-prior probabilities and their constant majority-class choice. Nonrecurrent
   learned comparator remains a separate future experiment, not part of this run.
4. Report all adjustments/exclusions, label coverage, class mix, learning curve,
   best/stopping epoch, equal-coin CE/Brier/accuracy, per-class errors, limitations.
   Forecast skill is NOT evidence of executable profit. Append final findings to
   project documentation and give concise user summary. Pause heartbeat on completion.

Historical cohort checks and synthetic tests are not a completed real training run.

## Discretionary adjustments

- Non-SOL-quoted pools are excluded with quote mint and reason recorded. Existing
  decoding/features/daily FX and 100-SOL gate assume SOL. This is an asset-support
  limitation, not an outcome filter; do not invent unsupported FX conversions.
- Coins with zero valid five-minute targets remain in their original cohort slots.
  All swaps are processed, but no gradient/optimizer update or fabricated score is
  produced. Equal-coin means and training priors use only scorable coins, with both
  total and scorable counts reported. This avoids selecting busier replacements.
  First observed case: ATDwbRj6xVkULQe2aa6dJQenFNX8uxfNNGVD2JuXpump (train rank 78).
  The existing 60-second endpoint freshness rule is unchanged; results are therefore
  conditional on having an observed sufficiently fresh endpoint, a selection limit
  that must be disclosed, not evidence of performance during illiquid silence.

At 17:40 UTC continuation: first unscorable coin has 134 swaps, all 134 endpoints
stale under the unchanged 60-second rule. A second has 129 swaps, likewise all
stale. Neither is replaced. New unscorable-coin regression verifies no weight or
Adam change, null metrics, retention in cohort counts, and unchanged prior among
scorable coins. All 34 regression tests pass. Restarted detached preflight PID
92452 and continuation PID 92453; preflight output now saved to `preflight.log`.

At 18:12 UTC: preflight PASSED all 100/50/50 slots. Training preparation stopped
before any updates because audit comparison treated integer bucket keys in RAM
as different from their JSON string keys on disk. Canonical JSON comparison fixes
this serialization-only bug; two regression tests verify equivalence and continued
rejection of real changes. No data or model-policy changes for this fix.

Restarted preparation/training PID 93329; first two coins prepared successfully.
All 36 regression tests pass. Cohort totals (before training): train 100 coins,
97 scorable, 376,661 swaps / 359,638 targets; validation 50 coins, 49 scorable,
226,343 swaps / 219,770 targets; test 50 coins, all scorable, 202,878 swaps /
199,049 targets. Unpriced zero-output transaction counts: 6 / 3 / 1 respectively.
Opening-buy exclusions: 39 / 11 / 12; non-SOL exclusions: 6 / 1 / 1. Four
unscorable coins remain in their slots. These are integrity/coverage counts,
not forecasting performance. Training and final test remain pending.
