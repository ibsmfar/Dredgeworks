# One-coin trial harness

The initially scaffold-only harness completed one explicitly authorized real-coin
trial on September 18. See [results](ONE_COIN_RESULT_2026-09-18.md). No scaler was
fitted. Existing collectors, raw data, and legacy code are untouched.
Further training requires authorization.

Subsequently, 20 additional passes on that same coin were explicitly authorized
and completed. See [the per-pass results](REPEAT20_RESULT_2026-09-18.md).

A separately authorized fresh-weight short-section diagnostic also completed:
[99.22% on 128 contiguous swaps](SECTION_OVERFIT_RESULT_2026-09-18.md).
This is intentional memorization, not held-out evaluation.

The subsequent authorized [first-ten-minute test](TEN_MINUTE_RESULT_2026-09-18.md)
retained all 5,139 swaps. It stopped after 104 passes at the time limit: 57.87%
final accuracy, 62.23% peak accuracy, not near-perfect fitting.

An authorized [500-pass continuation](TEN_MINUTE_PLUS500_RESULT_2026-09-18.md)
then reached 85.13% final / 87.10% best same-section accuracy. Model weights
continued from pass 104; Adam state was restarted once because it had not been
saved. This continuation now saves matching optimizer states as well.

## Exact flow

1. Read the earliest frozen graduation cohort (currently August 4) and order coins
   by graduation timestamp, migration slot, then mint as a deterministic tie-break.
   The mint tie-break orders equally timed coin candidates, NOT transactions.
   The user subsequently allowed any first-day coin: `--any-first-day-coin` indexes
   the smallest first-day shard once with bounded sequential reads and chooses a
   self-contained SOL coin, without looking at returns or learning outcomes.
2. Decode the first swap transaction. Reject only when an individual realized,
   fee-exclusive buy is >=100 SOL; consider the next chronological coin. Use actual
   quote transferred including LP fee minus LP fee, not an exact-quote request's
   requested budget. A non-SOL opening or ambiguous data stops for inspection;
   it does not silently count as passing or select a more convenient coin.
3. First full pass over the accepted coin: validate every nine-feature observation
   and retain only transaction-end timestamps and execution prices in RAM. No
   transaction database, materialized feature dataset, or saved per-swap predictions.
   Default price-tape safety cap is 64 MiB; overflow stops instead of spilling to disk.
4. Second full pass: stream swaps, transform the nine features, and train ONE epoch.
   A separate frozen copy of the initial model is evaluated alongside it on the
   same input chunks, so a baseline needs no extra archive pass.
5. Third full pass: reset context, freeze the trained weights, replay the same coin.
   This extra pass is the requested replay check; it is NOT unseen-data testing.
6. Save a new trial checkpoint, summary metrics, and manifest. Stop. No promotion
   to production, other coin training, automatic retries or additional epochs.

The opening check reads a short prefix before these full passes. Decoding uses
existing local event utilities read-only. Those dependencies remain in legacy-named
folders; they are not old model training pipelines. Full HSP3 pages, page checksums,
request chains, coverage bounds, decimal consistency, and reserve reconciliation
are checked. Sorting/deduplication buffers one slot; unresolved order fails closed.
Decoder errors or unsupported required inputs abort the selected coin rather than
silently skipping rows or selecting another coin. This may expose unresolved real
data cases when an authorized run first executes.

## Labels and chunks are different clocks

For each complete swap transaction at t, compare its last valid execution price
with the latest transaction-end execution price at or before t+300 seconds. Whole
transactions sharing the deadline second are ordered by slot/index; the last wins.
This has the archive's second-level timing precision, not a subsecond fill guarantee.

The endpoint must be within the explicitly configured `stale_seconds` and within
confirmed request coverage. End-of-coverage and stale targets contribute NO loss,
but their swaps remain in the recurrent context. No trade after the deadline is
used. Initial-pass reporting compares label availability at 30/60/120 seconds and
the configured tolerance. These are diagnostics, not adaptive threshold selection.
The five bucket boundaries remain [-20%, -5%, +5%, +20%].

Time chunks are anchored to graduation using the explicit `chunk_seconds`.
Each transaction stays intact. A busy interval is split at transaction boundaries
if necessary to honor `max_chunk_swaps`; one transaction larger than the cap stops
the trial. No synthetic rows or updates are generated for empty time intervals.
All swaps feed context; only transaction-final predictions contribute loss.
Memory carries across chunks; the gradient graph is detached after each chunk.

Training is OFFLINE supervised fitting: the answer tape is available to the loss,
never to the input encoder. Weight updates can already incorporate labels whose
deadline follows the next input observation. Therefore training-pass metrics are
not a causal online-trading simulation. Frozen pre/post replays are same-coin fit
checks, not proof of generalization or achievable fills. No loss-improvement or
accuracy guarantee is asserted after a single epoch.

## Settings require explicit choices

`trial_config.template.json` deliberately leaves unresolved settings null. It is
not runnable until filled. Required: endpoint staleness, time-chunk duration,
maximum swaps per chunk, Adam learning rate, gradient clipping bound, and seed.
Adam is the harness's initial optimizer choice, not a tuned result. The forecast
horizon is fixed at 300 seconds; chunk duration never changes it. Model size is
the existing 32-hidden-value GRU. CPU only, one PyTorch thread for an actual run.
Fixed transforms only; no statistical normalization is fitted in this trial.

Validate a filled config WITHOUT reading archives or starting training:

```sh
.venv-rl/bin/python -m alpha.gru.run_trial --config alpha/my_trial_config.json
```

Actual execution, ONLY AFTER USER AUTHORIZATION, additionally requires
`--execute-training --run-name NAME --fx-json PATH`. No default run launches.
Output is confined to `alpha/generated/gru_trials/NAME`; existing names are refused.

Supply a local FX JSON with `day`, `quote_asset` (SOL), `usd_per_quote`,
`available_at_epoch`, and a nonempty `source`. The rate must be finite/positive
and available no later than the start of the graduation day in America/Toronto,
within the preceding 24 hours. The caller must verify that availability timestamp;
the script checks consistency, not the truth of a claimed data source. No network
price lookup is performed and no hardcoded SOL price is fabricated. The same
rate remains fixed for all of that coin's history.

## Outputs and reproducibility

- `manifest.json`: schema, configuration, source paths/metadata, code hashes,
  coin selection/exclusions, FX provenance, coverage and label counts, run status.
- `trial.pt`: weights/configuration and identity standardizer in the versioned
  checkpoint format. Keep its adjacent manifest; it contains training settings.
- `report.json`: frozen-before, during-training, and frozen-after cross-entropy,
  accuracy, Brier score, confusion matrices, and optimizer-step count.

Every full pass recomputes the causal context from graduation. A streamed hash of
decoded swap fields and label-count checks detect changes between passes. A failed
run records failure and is not marked complete. No mid-run resume or optimizer
checkpoint is implemented; reruns need a new output name and fresh authorization.

## Tests

```sh
.venv-rl/bin/python -m unittest alpha.gru.test_setup alpha.gru.test_trial -v
```

Tests cover input width, causal initialization, missing-data refusal, state
separation, checkpoint schema, chronological deduplication, opening eligibility,
five-minute matching/staleness/coverage, transaction-final loss masks, time chunks,
one synthetic training pass, frozen replay, and no-execution-by-default CLI behavior.
