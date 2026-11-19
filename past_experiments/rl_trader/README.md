# One-Coin Recurrent RL Trader

This package is the clean implementation of
[`RL_COIN_TRADING_DOSSIER_2026-09-02.md`](../../docs/RL_COIN_TRADING_DOSSIER_2026-09-02.md).
It does not import the former LightGBM or four-minute Entry Evaluation systems.

Current priority: [observed-price learning baseline](../../docs/rl_trader/OBSERVED_PRICE_BASELINE_2026-09-04.md).
The user explicitly deferred detailed pool simulation: learn from actual swap
prices and flow, simple paper fills/costs/liquidity limits, then test frozen-policy
cost sensitivity. Virtual-reserve repairs are preserved but are NOT a blocker for
this separate baseline. Do not restart the old curve materialization queues.
New recent-day full
payload downloads run under `data/rl_coin_agent_v4/recent_curve_source/`, replacing
the stopped compact-v1 recent download workflow. Existing archives are preserved.

Current admission warning: historical `data/rl_coin_agent_v3/market` has an
explicit `TRAINING_BLOCKED.json` while older database transaction-order metadata
and confirmed omitted virtual quote reserves are repaired. Historical
materialization is intentionally stopped and its CLI currently fails closed;
do not restart the physical-reserve-only rebuilds. Both training paths enforce
the hold. Live `pool-state-v2` and `pool-state-v3-capture-unverified` recordings
are also ineligible pending full causal readiness checks. The corrected passive
collector is running; no policy is deployed. Read the
[September 4 live integrity audit](../../docs/rl_trader/LIVE_STREAM_INTEGRITY_AUDIT_2026-09-04.md)
before changing collector versions or admitting live campaigns.

## What now exists

- `rl_live_collector` discovers Pump.fun graduations through Helius LaserStream,
  watches them for 24 hours, and also reads Jupiter's 5-minute trending feed.
- The external wake gate is $120K-$7M market cap, 5-minute buy volume of at
  least `max($10K, 0.5% of market cap)`, and at least 48% buy share.
- First source wins, so Jupiter and LaserStream cannot open two active campaigns
  for the same mint.
- An activation requires a launch-bundle point estimate. The v1 estimate finds
  same-launch-slot buyers and reads their current remaining token balances.
- Every active campaign stores swaps and pool-state changes as separate event
  types. A liquidity removal updates executable reserves without being
  mislabeled as a sell; a drained pool becomes non-executable with a zero mark.
  Bundle updates and collector heartbeats live in the same RL-only SQLite DB.
  Heartbeats advance on delivered confirmed Solana slots, but their current
  consumption-time timestamps do not yet prove causal coverage through reconnects
  or a consumer backlog. Live training admission is blocked pending that repair.
- The causal feature builder creates one-second frames. The agent consumes 30
  completed frames and acts once every 30 seconds.
- The paper environment starts with $500 and supports target exposures of 0%,
  25%, 50%, 75%, and 100%. It is long-only and cannot use leverage.
- Reward is the change in log marked equity. Price impact is calculated from the
  observed constant-product pool reserves. Extra hindsight, runner, pullback,
  missed-upside, and churn penalties are absent.
- Selling does not end a campaign. The agent continues watching while flat and
  may re-enter.
- Campaign retirement occurs after five continuous minutes below $70K market
  cap or 30 continuous minutes without meaningful volume. A later resurgence
  must pass the complete funnel and opens a new campaign.
- Active live campaigns remain pending and cannot enter training replay. After
  retirement, the full market trajectory is validated and stored before the
  terminal policy episode is committed. Active campaigns use a frozen copy of
  the policy they started with; background training on previously committed
  campaigns cannot silently change their actor mid-campaign.
- New live campaigns run greedily with no random action override. Their frozen
  result is written separately as honest pre-admission forward evidence.
- After retirement, the same exogenous trajectory is replayed at all five fixed
  exposures and through three seeded sticky-random action paths. All paths are
  retained; profitable hindsight paths are never cherry-picked.
- Training replay samples campaigns first and action paths second, so generating
  alternatives cannot make one coin more prevalent than another.
- Live training is capped at 25 optimizer updates per admitted campaign. It
  catches up in bursts and then stops instead of overfitting one static buffer
  forever.
- Recovery checkpoints are written before each episode admission and every 100
  optimizer steps. Admission and optimizer ledgers record trajectory hashes and
  sampled episode IDs, so invalid evidence can be removed and later clean
  experience replayed from the newest compatible checkpoint.
- The learner is a recurrent dueling distributional Q network with prioritized
  sequence replay, importance weights, recurrent burn-in, multi-step targets,
  target network, five exposure actions, and 51 return quantiles per action.
- A chronological campaign split, training CLI, frozen evaluation CLI, compact
  trajectory shards, checkpoint resume, and MPS/CUDA/CPU device selection exist.

## Running state

The collector launch job remains installed and running:

```text
com.killtrenches.rl-collector
```

The v1 live paper agent (`com.killtrenches.rl-agent`) was deliberately stopped
before v2 training. It is not allowed to auto-deploy a development checkpoint.

Status:

```bash
scripts/rl_agent_status.sh
scripts/rl_agent_status.sh --watch 5
```

Their isolated artifacts live under:

```text
data/rl_coin_agent_v1/live/collector.sqlite
data/rl_coin_agent_v1/live/agent/
```

The old four-minute Entry Evaluation launch job is intentionally disabled.

## V2 development learner

`rl_trader/v2/` is an isolated recurrent PPO implementation. It keeps the same
causal one-second market frames, 30-second decisions, five long-only exposure
levels, and log-equity reward, but removes v1's fixed/sticky counterfactual
replay and automatic live checkpoint promotion.

Key differences:

- training features are robustly normalized using training campaigns only;
- the actor, critic, and future-path auxiliary heads share one recurrent state;
- auxiliary 30-second, 2-minute, and 5-minute return/upside/downside values are
  market-only targets and never policy inputs; horizons cut short by campaign
  retirement are masked out rather than mislabeled as complete futures;
- the recurrent state saved during rollout initializes each training chunk, so
  chunking does not erase all market history before the burn-in window;
- runner and crash campaigns are replayed more frequently early in training,
  annealing back to natural campaign frequency;
- a later development run may transfer only the causal market encoder,
  recurrence, and forecast head; the actor and critic remain fresh, and consume
  a detached causal market state and forecast values without trading gradients
  being able to rewrite the forecaster to justify a trade;
- checkpoint selection uses an untouched chronological validation partition;
- an untrained policy has equal action probabilities and deterministically
  resolves to 0% exposure, so no random initialized network can outrank the
  always-flat baseline by accident;
- the final chronological test partition is locked behind an explicit flag;
- split manifests pin every trajectory hash and training requires a fresh output
  directory, preventing silent data or checkpoint mixing.

The frozen first development corpus lives under:

```text
data/rl_coin_agent_v2/market/
data/rl_coin_agent_v2/prepared/
```

It contains 142 retired campaigns: 99 train, 14 validation, 12 provisional
holdout, and
17 later campaigns excluded because the same mint appeared in an earlier
partition. The validation set contains three campaigns with at least 50% mark
upside even though all 14 finish as losing full-campaign holds; this is a timing
test, not a reason to relabel or rebalance validation.

Those 142 trajectories and all live collector runs marked `swap-only-v1` are
now quarantined as development artifacts. They did not capture reserve-only
liquidity changes, so a rug could leave a stale tradable mark. The robust corpus
starts clean under `data/rl_coin_agent_v3/`; historical and live inputs are
admitted only after pool-state-aware reconstruction and terminal validation.

The first preparation pass accidentally exposed aggregate outcome composition
for the 12 holdout campaigns. No policy was evaluated on them, but they are not
claimed as a perfectly blind final test. Future campaigns still being collected
will form the genuinely unseen final cohort after the design is frozen. Current
preparation code writes no future-derived audit for a test partition.

V2 commands:

```bash
PYTHONPATH=. .venv-rl/bin/python -m rl_trader.v2 sync \
  --collector-db data/rl_coin_agent_v1/live/collector.sqlite \
  --trajectory-store data/rl_coin_agent_v2/market

PYTHONPATH=. .venv-rl/bin/python -m rl_trader.v2 prepare \
  --trajectory-store data/rl_coin_agent_v2/market \
  --output data/rl_coin_agent_v2/prepared

PYTHONPATH=. .venv-rl/bin/python -m rl_trader.v2 train \
  --trajectory-store data/rl_coin_agent_v2/market \
  --split data/rl_coin_agent_v2/prepared/split.json \
  --scaler data/rl_coin_agent_v2/prepared/scaler.npz \
  --output data/rl_coin_agent_v2/runs/NEW_RUN \
  --iterations 100 --evaluate-every 5 --device auto
```

Do not evaluate the provisional holdout partition during architecture or reward
tuning. A genuinely unseen later cohort collected after the design freeze will
be the final check.

Current development result: the first completed 100-iteration PPO run did not
beat always-flat validation. Its final policy used 25% exposure everywhere and
lost 17.34%. A forecast-fed, gradient-separated PPO follow-up was stopped when
exposure became strongly inversely related to both predicted and realized
upside. Neither policy is deployable. The reusable result is the causal market
representation and the evidence that the next learner should compare replayed
action values off-policy rather than continue this PPO formulation.

One-shot collector and training status:

```bash
scripts/rl_v2_status.sh
```

Pass a different run directory as its first argument when comparing later
development seeds.

## Verification and offline commands

```bash
PYTHONPATH=. .venv-rl/bin/python -m unittest discover -s rl_trader/tests -v
cargo test --bin rl_live_collector
PYTHONPATH=. .venv-rl/bin/python -m rl_trader smoke --replace

PYTHONPATH=. .venv-rl/bin/python -m rl_trader materialize \
  --collector-db data/rl_coin_agent_v1/live/collector.sqlite \
  --trajectory-store data/rl_coin_agent_v1/sequences

PYTHONPATH=. .venv-rl/bin/python -m rl_trader make-split \
  --trajectory-store data/rl_coin_agent_v1/sequences \
  --output data/rl_coin_agent_v1/splits/v1.json
```

GPU training consumes compact one-second numerical trajectories, campaign
boundaries, prices/reserves, and bundle estimates. Raw Solana transaction
payloads remain local and do not need to be uploaded to a rented GPU.

## Honest v1 boundaries

### Active corpus construction checkpoint (2026-09-04)

The current restartable historical materialization queue is defined in
`data/rl_coin_agent_v3/historical/materialization_queue.json`. Its process,
child PID, current day, and logs are recorded in
`data/rl_coin_agent_v3/historical/queue/status.json`. It processes August 24
and then the 20 older migration days as their verified repair archives become
available. This queue only constructs trajectories; completion is not training
approval or evidence of edge. The older repair-plan candidates are a selected
development population, not a complete natural-frequency test universe.

The newer-day exact download queue is
`ml_pipeline/run_recent_rl_enrichment.py`, with status in
`data/rl_coin_agent_v3/historical/recent_enrichment/status.json`. It advances
each ready day independently; August 27 through September 3 no longer wait
for the high-activity pools still being scanned on August 25 and 26. It reuses
the existing Helius fetcher, 48 workers, compact raw projection, APFS staging,
and checksum-verified external archival. There is no Helius credit cap.
Free-disk checks protect the machine from exhausting storage.

Historical admission now distinguishes planned intervals from completed
database scans and checksum-verified archive windows. Coverage is required
through genuine retirement, not beyond it. A still-active campaign at the
fetch horizon remains `needs_extension`; never turn that horizon into an exit.
Pool-state changes in the partial activation second carry forward into the
first complete feature second, including zero-liquidity events. That partial
second is not counted as a full second of observed flow.

Run the additional structural audit after a day completes:

```bash
PYTHONPATH=ml_pipeline:. .venv-rl/bin/python -m rl_trader.corpus_audit \
  --trajectory-store data/rl_coin_agent_v3/market \
  --report-root data/rl_coin_agent_v3/historical/materialization \
  --output data/rl_coin_agent_v3/historical/structural_audit.json
```

It verifies shard hashes, schemas, contiguous timestamps, first-campaign
uniqueness, reserve/mark/executability consistency, and report/index agreement.
It deliberately does not compute policy PnL or authorize training. During a
day build, committed shards can temporarily precede their final daily report.
Next required steps: triage the resulting missing-coverage/bundle/extension
worklists, finish causal live-stream parity review (including SDK reconnect
replay and duplicate handling), freeze provenance and chronological splits,
then start fresh recurrent off-policy training with explicit execution costs
and untouched final evaluation. Old swap-only weights/results remain excluded.

August 24 first-pass result: 345 candidates, 284 terminal trajectories passing
the structural audit, 48 requiring a longer market path, 12 with uncovered
intervals, and one without a recomputed current-gate activation. The selected
60 unresolved cases are being extended to three hours under
`rl_campaign_extension_3h_v1`; the plan is
`data/rl_coin_agent_v3/historical/extension_3h_2026-08-24.json`. This fetch
explicitly includes quiet-looking gaps rather than interpreting absent coarse
buckets as exact observations. Known launch-wallet history is also extended.
The three-hour boundary is another fetch boundary, never a forced terminal.

### Corrected recurrent training/evaluation contract

`Trainer._sequence_quantiles` excludes left padding from recurrent state and
warms real burn-in without gradients. A two-minute burn-in remains an
approximation to full campaign memory; it does not prove that long-context
state is fully reconstructed. New checkpoints carry
`recurrent-real-burnin-v2`, and resumptions reject older training semantics.
Non-finite loss or gradients abort before the optimizer steps.

The offline CLI now freezes metadata-only chronological splits with trajectory
hashes and purges campaigns whose outcomes cross the next time boundary.
Training uses a new output directory, stores the split/config/scaler identity,
and requires explicit pool/network fee assumptions. Scaler sampling is bounded
per campaign to fit the M1's memory. One- versus multi-step targets remain an
experimental choice (`--n-step`); an uncorrected long off-policy return can
mix behavior-policy actions into a control target. It should not be described
as an established best choice for this market. Comparative evidence from
[Hernandez-Garcia and Sutton](https://arxiv.org/abs/1901.07510) also cautions
against assuming that off-policy correction universally improves performance;
their task was mountain car, not trading.

Evaluation records one-second equity drawdowns between decisions, including
intra-interval collapse/recovery, and mean log return alongside arithmetic
return. Final test evaluation requires a separate JSON authorization pinning
`checkpoint_sha256`, `scaler_sha256`, and `split_sha256`; do not issue that file
during tuning. Synthetic pipeline probes under
`data/rl_coin_agent_v3/benchmarks/` validate software only and must never be
reported as market learning or performance evidence.

- This is paper-only. It cannot submit transactions.
- A working learner is not evidence of trading edge. Edge requires a frozen,
  later chronological test at natural runner prevalence.
- The bundle estimate follows launch-attributed wallets' current balances. It
  does not yet follow arbitrary multi-hop transfers through new wallets.
- The Pump.fun direct stream decodes PumpSwap pools. Jupiter-discovered older
  coins must also have a compatible PumpSwap pool; unsupported venues are not
  fabricated.
- If either long-running process dies mid-campaign, that policy episode is
  quarantined instead of silently reconstructed with changed actions.
- No detailed pre-activation history is invented. Funnel values at activation
  are explicit context; detailed sequential state begins at activation.
