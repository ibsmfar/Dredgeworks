# Parallel exploratory search

**Stopped at the user's request, 2026-10-01 03:43 UTC (September 30 Chicago).**
Sixteen initial fits and one confirmation fit completed; three confirmation fits
were interrupted. Saved checkpoints remain loadable. No three-seed finalist winner
was established. Heartbeat is paused; resumption requires new user approval.
See `stop_record.json` and the [current context/handoff](../../ALPHA_STRATEGY_DESIGN_2026-09-16.md#40-september-30-update-current-authority-and-task-status).
Per-trial running statuses and health_check.json are historical snapshots, not live jobs.

Implemented and launched September 30, 2026 after explicit approval. Run:
`alpha/generated/search_20260930_v1`. Consult its status for current progress;
launch began with train/validation input preparation, not completed model fitting.
Supervisor log: `alpha/generated/search_20260930_v1.supervisor.log`.
A thread heartbeat, `alpha-parallel-search-health-check`, initially checked every
three minutes, then every ten minutes at the user's request. It is now paused.
The stopped search used caffeinate to prevent idle sleep.
This is a search on the existing cohort, not cross-validation or evidence of profit.

## Frozen experiment

Train on the existing 100 training coins; select using the existing 50 validation
coins. The search does not decode, load, score, or select on the 50 test coins.
That test split has been examined in older experiments and is not a pristine
holdout. A later broad generalization claim needs fresh dates.

| Knob | Values |
|---|---|
| GRU hidden width | 32, 64 |
| GRU layers | 1, 2 |
| Adam learning rate | 0.0003, 0.001 |
| Train-fitted mean/std after existing transforms | Off, on |

Sixteen configurations, all starting fresh with seed 7. Select the top two and
run each afresh with seeds 17 and 29: **20 independent fits total**. Rank the
finalists by mean validation macro-F1 across their three seeds; report seed
standard deviation and minimum as well. No averaging weights or promotion to prod.

Each fit has at most 40 epochs. Save the epoch with the highest **active validation
macro-F1**. A gain of more than 0.001 over the last significant best resets
patience; stop after eight epochs without such a gain. Smaller improvements still
save the numerical best checkpoint. Exact epoch-score ties keep the earlier epoch.
Configuration ties use lower active validation cross-entropy, then configuration
ID. Finalist mean-score ties similarly use mean active CE, then configuration ID.

Macro-F1 is calculated from the sum of per-coin normalized confusion matrices,
averaged across eligible coins, then F1 averaged across all five classes. It is
**not** raw-swap-weighted F1 or the average of independently calculated coin F1s.
Undefined class precision/recall/F1 is zero. Quiet metrics are reported separately,
not included in the selection score. Training still minimizes ordinary CE.

Everything else stays fixed: current **eleven-input quiet-aware contract** (the
nine original measurements plus trade identity and price age, not bundle inputs),
five-minute rolling endpoint labels, ordinary loss, equal total coin influence,
80/20 active/quiet within each coin, one optimizer step per coin, gradient clipping
at 1, no dropout, and existing 60-second / maximum-2048-row chunk boundaries.
Internal transaction swaps are not split or separately scored. Context carries
through chunks and resets between coins; backpropagation detaches at chunk edges.

Logs and all other existing transforms remain enabled in both scaling conditions.
Mean/std fits only on training coins with the existing eligible-row weights;
binary features remain unchanged. Preprocessing is upstream, not inside the GRU.
The fixed opening filter is already reflected in the frozen cohort; search does
not choose new coins or change exclusion criteria.

## Parallelism and storage

Up to eight macOS **spawn** worker processes, one Torch intra-op/inter-op thread
each, with BLAS/OMP thread caps. Each worker trains one independent model at a
time. Sequential dependencies within a coin or fit are unchanged. Slots take the
next configuration as soon as a job finishes; the confirmation stage has four jobs.

Prepare train/validation inputs once, verify raw archive checksums and previous
per-coin audits, and store a numeric `inputs.pt` cache inside this new run folder.
No raw database or additional raw archive copy is created. Workers memory-map the
same file and reuse clean OS-backed pages; they do not get pickled full-dataset
copies per job. Mappings are private and used read-only by convention, not
OS-enforced immutable tensors. Regression tests verify no input mutation.

Each process has independent model weights, optimizer, random seeds, recurrent
state, checkpoint directory and logs. There is no shared trainable state.
Input preparation is bounded to 1 GiB of unscaled tensors, not a whole-process
memory guarantee. No benchmark establishes an eightfold speedup or a two-hour ETA.
Eight workers share four performance and four efficiency cores on this M1.

`control.json` controls admission with `{"max_workers": 8}`. Lower it to 4 or 2
if throughput suffers, or 0 to drain active jobs and stop as paused. Reductions
do not interrupt currently running fits. On macOS, non-normal system memory
pressure automatically lowers new-job admission to one until pressure recovers.
Unknown pressure signals are recorded as null, not interpreted as healthy.
This is not automatic thermal or throughput optimization. Worker logs/epoch
timings and supervisor status expose progress for a human decision.

## Launch / resume (only after approval)

From `/Users/ibrahim/anon_code/kill_trenches`, preview without preparing data,
creating a run folder, or training:

```sh
.venv-rl/bin/python -m alpha.gru.search
```

Launch the approved search in a new, isolated directory:

```sh
.venv-rl/bin/python -m alpha.gru.search --execute --workers 8 --output alpha/generated/search_20260930_v1
```

Resume after interruption using the identical code, Torch version and protocol:

```sh
.venv-rl/bin/python -m alpha.gru.search --execute --resume --workers 8 --output alpha/generated/search_20260930_v1
```

Restore `control.json` above zero before resuming a deliberately drained run.
Its cap must not exceed the CLI worker limit. Failed jobs are retried from their
last epoch checkpoint; diagnose their logs first. A failure stops admission of
new jobs while other active jobs finish. No failures are silently skipped.

Two supervisors cannot own one folder. Trial locks also prevent a resumed
supervisor from conflicting with a still-running orphan worker. Do not start
other full searches alongside this one without accounting for combined resources.

Epoch checkpoints atomically save model, optimizer, Torch/shuffle RNG, best
weights, patience and full history together. An incomplete epoch is replayed
from its last completed boundary. Completed trials are returned unchanged after
identity/checkpoint validation. Resume verifies protocol/code and input-cache
hashes; it does not re-read raw archives once a verified cache exists. Partial
input preparation must restart; no incomplete cache is accepted.

## Artifacts and interpretation

- `protocol.json`, `inputs.json`, `inputs.inspection.json`, `standardizer.json`:
  frozen settings, source/audit evidence and train-only preprocessing.
- `status.json`, `control.json`: queue, active jobs, pressure and admission limit.
- `trials/<configuration>_s<seed>/`: independent `worker.log`, `status.json`,
  `latest.pt`, `best.pt`, `history.json`, `result.json`.
- `initial_leaderboard.json`, `finalists.json`, `confirmation_leaderboard.json`,
  `summary.json`, `SUMMARY.md`: selection record and final seed comparison.
- `baseline.json`: train-fitted active/quiet constant-frequency baseline on validation.

Every epoch records active/quiet per-class precision, recall, F1, balanced
accuracy, raw and equal-coin confusion matrices, CE, Brier and accuracy. Best
checkpoints additionally get +20% probability ranking/calibration diagnostics,
including reliability bins. Probability metrics are diagnostics, not hidden
alternative selection criteria. Finalists may improve F1 while worsening
probability calibration; both must be discussed before changing strategy.

`best.pt` is an inference checkpoint carrying architecture and optional scaler;
`latest.pt` is a resumption checkpoint. `search.load_model()` loads best weights
and returns the scaler separately for upstream input handling. Neither loader
launches trading. Old experimental weights are untouched.

Synthetic tests exercise all 16 configurations plus four seed reruns on tiny
artificial histories using eight actual spawn workers. They also cover matching single-worker
semantics, exact epoch-boundary resumption, completed-job reuse, input immutability,
train-only standardization, split rejection, checkpoint reloads, macro-F1/patience
selection, admission controls, locks and dry-run safety. Synthetic results are
infrastructure checks, not estimates of Emerald accuracy or throughput.
