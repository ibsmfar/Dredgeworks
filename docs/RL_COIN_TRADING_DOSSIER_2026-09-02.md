# RL Coin-Trading Dossier

**Prepared:** 2026-09-02  
**Repository:** `/Users/ibrahim/anon_code/kill_trenches`  
**Status:** authoritative specification; runnable paper-only v1 implemented 2026-09-03 under `rl_trader/` and `src/bin/rl_live_collector/`
**Scope:** one-coin-at-a-time, long-only, paper/simulated reinforcement learning for Pump.fun post-graduation campaigns  

> This document supersedes every earlier recommendation to make a supervised
> LightGBM probability model or a fixed four-minute Entry Evaluation model the
> central trading intelligence. Those artifacts are historical research only.
> Raw transactions, causal decoding, collection infrastructure, bundle research,
> and data-integrity lessons remain valuable. Old supervised targets, models,
> thresholds, replay bots, and four-minute episode semantics do not define this
> project.

---

## 1. Executive decision

Build a **recurrent, distributional, off-policy RL agent** that learns how to
trade one activated coin throughout an evolving campaign.

The external funnel decides when a coin deserves the agent's attention. Once
activated, the agent continuously observes the coin whether it is flat or long.
Every 30 seconds it may choose a target exposure of 0%, 25%, 50%, 75%, or 100%
of a standardized $500 paper account. It may enter, add, hold, reduce, exit, and
re-enter. Exiting does not end the episode. The episode ends only when the
external campaign controller declares the campaign structurally dead. A later
funnel activation is a new resurgence campaign.

The agent is not trained to predict a fixed future label. It is trained from the
consequences of sequences of actions. Its primary objective is compounded
marked-equity growth after actual trading costs. A recurrent network maintains
memory of the evolving market. A distributional value head estimates a range of
future returns for every permitted exposure rather than only an average.

The initial implementation is deliberately **not**:

- a good-coin/bad-coin classifier;
- a fixed-horizon +X%/-Y% probability system;
- a four-minute observation followed by one verdict;
- a tree of manually coded Strategy 4 entry/exit conditions;
- a portfolio allocator;
- leverage, shorting, or borrowing;
- a real-money learner;
- an instruction to trade every activated coin;
- a claim that RL can create predictive information absent from the market.

---

## 2. Why the project changed direction

Earlier supervised work asked variations of:

- will price touch +50% or -20% within 30/60/120/300 seconds;
- what return bin will occur at a fixed future horizon;
- after four minutes of detailed observation, is this a good entry;
- can a rule-based bot translate those probabilities into trades.

Those questions produced information about short-horizon outcomes, but they did
not directly learn the sequential trading problem. Repeated predictions were
treated too independently. The execution bot had no learned concept of the
reason for entry, evidence strengthening or weakening, acceptable pullbacks,
commitment, adding, trimming, re-entry, or the cost of changing its mind.
Rapid-fire position flipping was therefore as much a policy-design failure as a
forecasting failure.

The four-minute approach was more restrictive. It treated one arbitrary moment
as a final interpretation even though the campaign continued changing. Markets
do not remain correctly classified. A human trader continually updates a belief
and position as new evidence arrives.

The new formulation is:

> Given the entire causal campaign history, the current market state, and this
> coin's current position, what exposure should be held now?

This is a sequential control problem under partial observability. A recurrent
RL policy is a coherent way to represent it.

---

## 3. Authority and separation from obsolete work

### 3.1 Authoritative sources for this project

An agent beginning with no context must read, in order:

1. this dossier;
2. the current git status;
3. the new RL package README once it exists;
4. the live collector status and its exact configuration;
5. versioned data manifests and experiment contracts.

`MASTER_CODEX_HANDOFF_2026-08-28.md` is still authoritative for historical raw
collection, HSP3 storage, native-SOL repair, and the chronology of the old work.
It is **not** authoritative for the current model objective.

### 3.2 Obsolete as decision intelligence

Do not train, resume, deploy, or use as the new policy:

- `ml_lab/train_entry_evaluation_model.py`;
- `ml_lab/train_entry_evaluation_model_v2.py`;
- `ml_lab/run_entry_model_pipeline_v2.py`;
- the four-minute Entry Evaluation dataset contract;
- `ml_pipeline/run_walk_forward_validation.py` for the former 12 supervised heads;
- `ml_pipeline/replay_model_execution.py` as evidence of the new policy;
- the old LightGBM/logistic models and probability thresholds;
- Strategy 4's manually coded funding, scaling, holding, and exit tree.

The current process writing
`data/entry_evaluation_model_v1/live/collector.sqlite` is still running as of the
snapshot in section 19. It is useful as interim collection and funnel evidence,
but its four-minute candidate lifecycle is not the RL trajectory contract.

### 3.3 Preserve and reuse

Do not confuse obsolete modelling with obsolete evidence. Preserve:

- exact raw transactions and signatures;
- pool mappings and migration discovery;
- causal timestamps and SOL/USD conversion;
- native-SOL normalization and decoder repairs;
- Helius LaserStream connection/replay plumbing;
- Jupiter radar discovery plumbing;
- Pump.fun graduate monitoring;
- static and dynamic bundle-reconstruction code after independent validation;
- raw-first HSP3 archive machinery;
- data-quality tests, manifests, checksums, and provenance;
- historical strategy logs as behavioural evidence and baselines.

### 3.4 New namespace

New implementation and artifacts must not be placed under `ml_lab/out` or the
Entry Evaluation directories. Use:

```text
rl_trader/                         # source package, environment, model, trainer
data/rl_coin_agent_v1/raw/         # durable raw campaign evidence or references
data/rl_coin_agent_v1/sequences/   # versioned one-second causal sequences
data/rl_coin_agent_v1/replay/      # replay buffer shards and indexes
data/rl_coin_agent_v1/runs/        # immutable experiment outputs
data/rl_coin_agent_v1/live/        # live-paper state and checkpoints
```

Never make a training job discover inputs through a broad glob spanning old ML
directories. Every run receives an explicit manifest.

---

## 4. Problem definition

### 4.1 Unit of attention

The unit is one **campaign**, not one coin lifetime and not one trade.

A campaign begins when the observation funnel activates a mint. It may contain
zero trades, one trade, or many entries and exits. The agent stays active after
an exit. A campaign ends only through the external retirement controller.

The same mint may have a later resurgence campaign, but resurgences are treated
as fresh episodes in v1. Cross-campaign memory for the same mint is deferred.

### 4.2 Phase-1 scope

- One coin per isolated environment.
- Standardized starting equity: $500.
- Long or flat only.
- No leverage is possible or permitted.
- Maximum target exposure: 100% of that environment's current equity.
- The neural-network weights learn across all campaigns.
- PnL or outcomes from unrelated coins are not policy inputs.
- Portfolio capital allocation and simultaneous positions are deferred.

This isolation prevents the agent from learning superstition such as reducing a
high-quality coin because an unrelated prior trade lost money.

### 4.3 Market interaction assumption

At a $500 paper size, the agent's actions are assumed not to alter the recorded
market path materially. This makes a historical or captured live campaign an
exogenous replay environment. The same market sequence can be replayed with
different action sequences.

This assumption must be checked against pool depth. If a $500 action would have
material price impact, the environment must calculate it from executable pool
state rather than use the untouched marked price.

---

## 5. Lifecycle state machine

```text
CHEAP_MONITORING
    |
    | observation funnel activates
    v
ACTIVE_CAMPAIGN (agent observes continuously)
    |-- flat
    |-- enter
    |-- add
    |-- hold
    |-- reduce
    |-- exit -> remains ACTIVE_CAMPAIGN and may re-enter
    |
    | retirement controller confirms structural death
    v
RETIRED (position forcibly liquidated if executable)
    |
    | full funnel activates again
    v
NEW ACTIVE_CAMPAIGN (new resurgence episode)
```

### 5.1 Activation

The funnel is external to the agent. It is an attention/compute gate, not a
claim that the coin should be bought.

The currently running collection funnel is a provisional wake mechanism:

- Jupiter token radar plus direct Pump.fun graduate monitoring;
- Pump.fun graduates are cheaply followed for 24 hours;
- market cap at least $120,000 and no more than $7,000,000;
- five-minute buy volume at least the greater of $10,000 or 0.5% of market cap;
- buy share at least 48%;
- fresh activity must exist;
- one fresh qualifying decision is sufficient in the collection launcher;
- the former high-turnover exception is disabled in collection-only mode;
- first discovery source owns the campaign to avoid Jupiter/graduate duplicates.

These values are inherited operationally, not proved optimal. Funnel recall is
a hard ceiling on what the RL agent can learn and trade. A late activation can
only teach the agent about the remaining move, not the missed earlier leg.

### 5.2 Activation state

The system does not possess a detailed pre-activation history because it begins
paying close attention only after the external funnel fires. Do not invent or
backfill one for v1. At activation, initialize the recurrent state cold and give
the policy the causal funnel snapshot that actually existed at that moment:
market cap, rolling five-minute volume and buy share, activation source, pool
identity, and the point bundle estimates defined below. Detailed one-second
state collection begins at activation and continues until retirement.

The agent may act on the first 30-second decision boundary after activation. It
does not wait for a fixed four-minute observation.

### 5.3 Retirement

The user-set absolute retirement rule is:

> Market cap remains below $70,000 continuously for five minutes.

One wick or bad price print does not retire the campaign. The five-minute timer
resets if reliable market cap returns to at least $70,000.

At retirement:

- the episode terminates;
- any open position is submitted for liquidation at the next executable state;
- inability to exit is recorded and valued conservatively, potentially at zero;
- recurrent state is discarded;
- the mint returns to cheap monitoring;
- only a complete new funnel activation creates a resurgence episode.

A coin can remain above $70,000 but become uninteresting. Retire it after thirty
continuous minutes in which its rolling five-minute total executable swap
volume never reaches the greater of $10,000 or 0.5% of current market cap. Tiny
maintenance trades do not keep an episode alive. A later full funnel activation
creates a new resurgence episode.

---

## 6. Observation and decision clocks

The system separates observation frequency from action frequency.

### 6.1 Decided v1 timing

- Ingest every relevant swap/event.
- Aggregate a causal one-second microstate, including explicit empty seconds.
- Update recurrent state every second.
- Permit a new target-exposure action every 30 seconds.
- Hold the previous target between action boundaries.
- Accumulate economic reward throughout the 30-second action interval.

Why 30 seconds rather than one minute: these markets can reverse materially
inside a minute. Why not act after every swap: it creates enormous action-path
branching, encourages reaction to micro-noise, and makes training cost depend on
manufactured transaction spam. The model still observes every swap through the
one-second state stream.

This is a versioned starting decision. A later ablation may compare 15, 30, and
60 seconds on identical held-out campaigns. The cadence must not be tuned on the
final test period.

### 6.2 Time semantics

- Use exchange/block timestamps for market ordering.
- Preserve local observation timestamps separately for operational latency.
- Never let events after an action timestamp influence that action's state.
- A one-second bucket closes before it becomes an input.
- Missing data, zero activity, and collector outage are different states.
- A collector outage creates an invalid/unknown interval, not an empty market.

---

## 7. State representation

The feature builder is causal, versioned, and identical between training replay
and live serving. Continuous values are inputs; they are not hard trading rules.

### 7.1 One-second microstate

For each elapsed second preserve or derive:

**Price and valuation**

- first, last, high, and low executable token price;
- market cap using fixed supply and causal SOL/USD;
- one-second return;
- displacement from activation price;
- distance from campaign high and low;
- current drawdown from campaign high;
- realized range and volatility;
- whether price is stale because no executable swap occurred.

**Flow**

- buy quote volume and sell quote volume in SOL and causal USD;
- net flow;
- buy and sell counts;
- total transaction count;
- trade-size mean, median, upper quantiles, and maximum;
- buy/sell size asymmetry;
- seconds since last buy, sell, and any swap.

**Participation**

- unique buyers and sellers;
- new versus returning participants within the campaign;
- net new buyers;
- repeated-wallet activity;
- top-1/top-5 wallet share of flow;
- concentration of volume and token accumulation;
- creator or launch-linked cohort activity when causally known.

Do not feed raw wallet public keys as categorical identities in v1. That invites
memorization of historical wallets rather than learning behaviour. Aggregate
wallet behaviour is permitted.

**Price response and market quality**

- price movement per unit of net flow;
- retained displacement after buys;
- rejection after buys;
- price damage per unit of selling;
- recovery after selling;
- directional efficiency versus choppiness;
- turnover relative to market cap and, when exact, liquidity;
- discrepancy between enormous turnover and limited retained price movement;
- burstiness and regularity of inter-arrival times.

These measurements are intended to let the model distinguish organic expansion,
absorption, exhaustion, manufactured churn, and structural failure without hand
assigning those labels.

**Liquidity/pool state**

- exact reserves when reconstructable;
- executable marginal price;
- quoted price impact for the standardized action size;
- reserve changes and pool identity;
- explicit availability flags when any field is unknown.

Never fabricate liquidity from market cap.

### 7.2 Multi-timescale context

Alongside the one-second values, compute causal summaries over:

- 5 seconds;
- 15 seconds;
- 30 seconds;
- 60 seconds;
- 120 seconds;
- 300 seconds.

These are representation scales, not gates or prediction horizons. For each
scale, preserve levels, changes, acceleration/deceleration, concentration, and
price response. The LSTM additionally carries context across the campaign.

### 7.3 Bundle state

Bundle information is included only if its construction is independently
verified and live-causal.

The authoritative design for detecting launcher/rugger-controlled inventory is
`BUNDLE_LAUNCH_ATTRIBUTION_SPEC_2026-09-02.md`. It supersedes any interpretation
of the current same-slot fingerprint as ground-truth bundle ownership.

V1 policy inputs are best-estimate point values, not subjective confidence
scores:

- estimated operator-controlled supply at launch;
- estimated operator-controlled supply remaining now;
- estimated attributed supply sold or transferred out recently;
- estimated attributed-wallet count.

The calculation must run identically in live collection and replay. No bundle
confidence or missingness field is fed to the policy. If the estimator suffers
a technical failure, the episode is flagged as an infrastructure failure and
is not silently assigned zero bundle supply. The underlying attribution
evidence remains in diagnostics so the estimator itself can be audited without
asking the trading policy to interpret a made-up confidence number.

Current implementation audit, 2026-09-02:

- `src/bundle_fingerprint.rs` calls at most the first five consecutive positive
  signer buys in the creation slot a bundle fingerprint. Same-slot adjacency is
  a useful launch-cohort heuristic, but it does not prove common control or Jito
  bundle membership; independent buyers can share a slot and coordinated
  wallets can evade the rule.
- The separate 120-second early-buyer cohort is useful context but must not be
  described as the same thing as the initial bundle.
- `ml_pipeline/bundle_state.py` intentionally reconstructs a known-initial-owner
  lower bound. Transfers to undiscovered related wallets leave the tracked set,
  so it cannot claim complete operator inventory.
- Existing structural tests pass (one Rust unit test and thirteen Python bundle/
  feature tests), but they do not establish accuracy on real launches.

Therefore the current same-slot implementation must be replaced before v1
training. The replacement will emit the point estimates above and use the same
causal transaction-attribution procedure live and in replay. Its estimates are
necessarily estimates, but the policy contract will not contain a subjective
confidence score.

### 7.4 Position state

The policy receives only this campaign's execution state:

- current target and actual exposure fraction;
- token quantity;
- cash and marked equity;
- pending/unfilled action state;
- time since the last exposure change;
- cumulative paid fees;
- whether executable liquidity currently exists.

Average entry price and unrealized PnL may be recorded for diagnosis. They are
not assumed to contain forward market information and should enter through a
separate position-state branch if included. An ablation must check whether they
improve decisions or teach entry-price anchoring.

The policy never receives another coin's PnL, recent portfolio win/loss streak,
or global bankroll state in phase 1.

### 7.5 Normalization

- Preserve raw values in storage.
- Use `log1p` transforms for heavy-tailed non-negative quantities.
- Prefer ratios to market cap/liquidity where economically meaningful.
- Fit robust scalers only on training dates.
- Carry explicit missingness and outage masks.
- Apply any clipping only after recording raw values and version its bounds.
- Do not calculate normalization statistics over validation, test, or future
  live campaigns.
- Do not normalize a coin using statistics from its own future.

---

## 8. Neural architecture

### 8.1 Selected family

Start with a **recurrent distributional value agent**, conceptually combining:

- an input encoder for the one-second feature vector;
- an LSTM recurrent core;
- a distributional Q head based on quantile regression;
- one return distribution for each of the five target exposures;
- a target network and Double-Q style action selection;
- prioritized sequence experience replay with importance correction.

Relevant foundations include R2D2-style recurrent replay and QR-DQN/IQN-style
distributional value estimation. This is not a commitment to copy a paper's
complete architecture or hyperparameters.

### 8.2 What the network produces

For each action boundary and each target exposure, predict quantiles of the
future cumulative campaign reward:

```text
state -> {
  0%:   distribution of future compounded reward,
  25%:  distribution of future compounded reward,
  50%:  distribution of future compounded reward,
  75%:  distribution of future compounded reward,
  100%: distribution of future compounded reward
}
```

The policy initially selects the exposure with the highest expected return under
the chosen utility. Quantiles are retained so downside tails, ordinary outcomes,
and rare extreme upside are not collapsed into one mean.

### 8.3 Why not continuous SAC first

Soft Actor-Critic is an off-policy actor-critic method suitable for continuous
exposure. It is a credible later challenger. It is not v1 because continuous
actions are harder to diagnose and reward bugs have more ways to express
themselves. Five discrete levels answer the economically important sizing
question while keeping behaviour inspectable.

### 8.4 Why recurrence is required

A snapshot does not distinguish the same current volume produced by acceleration,
decay, resurgence, or churn. The recurrent state must represent the order and
persistence of events. Live inference carries this state forward. Training uses
sequential replay with burn-in so sampled chunks reconstruct a valid hidden
state rather than pretending every chunk begins from a blank market.

Exact LSTM width, number of layers, replay chunk length, burn-in length, quantile
count, learning rate, and target-update interval are implementation parameters,
not domain truths. They must be recorded per run and selected only through the
development split.

---

## 9. Actions and execution

### 9.1 Action meaning

The action is the target fraction of current isolated campaign equity invested
in the token:

```text
A = {0.00, 0.25, 0.50, 0.75, 1.00}
```

The executor trades only the difference between actual and target exposure.

- 0% -> 50% is an entry/add;
- 75% -> 75% is a hold;
- 100% -> 25% is a reduction;
- any exposure -> 0% is an exit;
- 0% -> positive after an earlier exit is a re-entry.

### 9.2 Fill model

- No invented five-second delay.
- Decision timestamp is exact.
- Fill occurs at the first causally executable pool state after the decision.
- Calculate swap fee, network fee, and price impact from pool state where
  possible.
- If no executable trade exists, the action remains unfilled and the state says
  so.
- A rug can gap through intended exits; do not fill at a nonexistent mark.
- Record both decision price and executable fill price.

The purpose is economic realism, not conservatism for its own sake.

### 9.3 Rapid trading

Rapid trading is allowed. There is no aesthetic penalty for changing exposure.
Actual execution costs accumulate. Add an explicit turnover regularizer only if
the simulator demonstrably omits a real cost or actions become operationally
impossible. A rapid strategy that remains profitable out of sample after actual
costs is legitimate edge.

---

## 10. Reward and objective

### 10.1 Primary reward

For each transition, use change in marked logarithmic equity after costs:

```text
r_t = log(W_{t+1} / W_t)
```

`W_t` is cash plus executable marked value of this campaign's open position.
Realized and unrealized PnL are economically equivalent. Waiting until exit to
recognize losses would let the agent game the objective by refusing to sell.

When undiscounted step rewards are summed across the campaign:

```text
sum(r_t) = log(W_final / W_initial)
```

This directly represents compounded growth. A fall followed by a full recovery
cancels mathematically, excluding costs. The agent is not permanently punished
for a volatile pullback that recovers.

### 10.2 Discounting

Use no discounting or a value extremely close to one across the bounded campaign.
Heavy discounting would silently define a scalping preference and undervalue the
later portion of a runner. The exact numerical choice must be stress-tested for
training stability without materially changing the economic horizon.

### 10.3 Bankruptcy

Logarithm of zero is undefined. If executable equity reaches zero or the token
becomes unliquidatable with no defensible value:

- terminate the economic position;
- set an explicit bankruptcy/total-loss flag;
- apply a finite, predeclared terminal reward floor equivalent to near-zero
  recoverable equity;
- never replace the outcome with a routine stop-loss fill.

The terminal floor is a numerical device and must not make total loss look less
serious than it is in reported metrics.

### 10.4 No initial shaped rewards

Do not initially add rewards for:

- entering;
- holding;
- exiting;
- being correct about a label;
- trading frequently or infrequently;
- avoiding every pullback;
- capturing a manually defined runner;
- selling near the future top;
- buying near the future bottom.

The monetary consequence is the reward.

### 10.5 Missed upside and counterfactual regret

Do not directly penalize an agent because the future maximum price exceeded its
exit price. Such a penalty requires an arbitrary hindsight horizon and can teach
buy-everything/hold-forever behaviour.

Instead, replay the same exogenous campaign with alternative action sequences.
An early-exit trajectory earns less than a correctly held trajectory; it loses
the value comparison without an invented penalty. Because the action does not
move the market, immediate one-step outcomes for all five target exposures can
often be calculated from the same transition.

Record counterfactual regret as diagnostics, not primary reward:

- available upside after activation;
- upside captured while exposed;
- upside missed while flat;
- profit surrendered after peak marked equity;
- loss avoided by reducing/exiting;
- loss amplified by adding;
- quality and timing of re-entry.

### 10.6 Risk treatment

Initial environment constraints:

- long/flat only;
- no leverage;
- maximum 100% exposure;
- structural retirement;
- actual executable fills.

Do not add a generic per-step drawdown penalty initially. Mark-to-market losses
already affect reward and repeated drawdown penalties could make the agent cut
every volatile winner. Measure maximum drawdown, tail loss, and ruin separately.
If unacceptable risk remains despite positive growth, add a specific constraint
addressing the observed failure.

### 10.7 Flat policy

Flat forever receives zero monetary return. It is not artificially punished.
If all tradable relationships are negative after costs, flat is the correct
answer. Exploration and counterfactual replay—not a participation bonus—must
teach the agent when trading improves value.

---

## 11. Experience collection and replay

### 11.1 Live paper interaction

The agent may act against the live feed, but all actions remain paper-only in
phase 1. New live campaigns use a frozen **greedy** copy of the policy available
at activation. Random exploration is not mixed into the reported live result.
Every state, proposed action, fill, reward, next state, policy version, and
termination reason is recorded. This makes each newly completed campaign an
honest prequential test: the policy did not train on that campaign before acting.

An active campaign is **pending evidence**, not training evidence. It must not
enter the learner's replay buffer while it is still running. At retirement the
complete market trajectory is first validated and durably materialized. Only
then is the terminal policy episode committed to replay. A failed or
interrupted campaign is quarantined before it can alter model weights.

At retirement, deterministic fixed-exposure paths and seeded sticky-random
paths are generated from the same exogenous market trajectory. These paths are
calculated only after the live greedy result is frozen. The complete package is
validated and admitted atomically. Every admission records the campaign,
immutable trajectory hash, policy version, all episode IDs, optimizer step, and
a recovery checkpoint taken before the package could first be sampled. Every
optimizer step records the exact episode IDs sampled. If evidence is later
invalidated, remove the whole campaign package, restore the newest checkpoint
that predates its admission, and replay later valid evidence. Neural weights
are never assumed to support surgical subtraction of one bad episode.

### 11.2 Durable campaign capture

One live pass is insufficient. Persist the complete causal campaign so it can be
replayed many times. Store raw evidence or an immutable reference plus a
versioned one-second materialization. The environment must reproduce the same
state sequence deterministically from a manifest and seed.

### 11.3 Counterfactual replay

Do not enumerate the impossible full action tree. Sample action trajectories,
bootstrap future values, and reuse them through an off-policy replay buffer. At
one decision state, evaluating all five Q-distributions is one network forward
pass, not five separate market simulations.

The implemented v1 package contains the observed live-greedy path, constant
0%, 25%, 50%, 75%, and 100% exposure paths, and three deterministic seeded
sticky-random paths operating at short, medium, and long holding cadences.
Every path is retained; the system never selects only whichever path hindsight
says was profitable. Future prices determine rewards but never enter an action
policy's observation.

Replay sampling first selects a campaign and then a path within that campaign.
TD-error prioritization operates with importance correction at both levels.
Therefore, generating eight alternatives for one coin cannot make that coin
eight times more important than a coin with one path.

Optimizer work is bounded at 25 updates per admitted campaign in live v1.
Training catches up in local bursts and then stops until new campaigns arrive.
It must not perform unlimited updates against a fixed replay buffer and call
the resulting overfit “learning.” The 25-update value is an initial engineering
budget, not a proven optimum; change it only from measured learning curves.

### 11.4 Rare-event sampling

The market is extremely right-skewed. Uniform transition sampling will be
dominated by dead and ordinary seconds; uniform campaign sampling may still
produce batches with no major runners.

Use stratified/prioritized **sequence** replay so rare informative trajectories
are learned from repeatedly. Correct sampling bias with importance weights or a
predeclared equivalent. Do not simply call future winners twenty times more
probable in the objective.

The rule is:

> Teach rare campaigns frequently; grade the agent at their natural frequency.

The final chronological evaluation contains every eligible campaign, including
rugs, manufactured churn, quiet failures, moderate moves, and rare runners.

### 11.5 Sequence integrity

- Sample contiguous sequences, not shuffled individual seconds.
- Include recurrent burn-in before the learning portion of a sequence.
- Do not cross campaign boundaries.
- Long campaigns must not dominate solely because they contain more seconds.
- Preserve terminal transitions and unfilled-exit events.
- Prioritization must not evict rare total-loss or runner sequences merely
  because they are old.

---

## 12. What the agent is expected to learn

No manual label is supplied for these concepts. Successful policy/value learning
may form internal representations of:

- onset of genuine attention;
- organic participation versus a few wallets recycling volume;
- whether price is responding efficiently to buying;
- whether sell pressure is absorbed;
- whether activity is accelerating, persisting, decaying, or resurging;
- whether a spike is exhausted;
- whether a pullback is normal volatility or structural trend loss;
- when remaining upside justifies entering after confirmation has emerged;
- when to add without moving average exposure catastrophically late;
- when to hold through oscillation;
- when to reduce or exit;
- when an exit was temporary and re-entry is justified;
- when a campaign deserves no trade at all.

The agent does not need to identify every runner before it begins. It needs to
recognize useful evidence early enough that sufficient upside remains, while
avoiding enough catastrophic failures for the total policy to compound.

---

## 13. Assumption register

Assumptions are not facts. Every experiment report must state which assumptions
it relies upon and what would falsify them.

| ID | Assumption | Why it matters | Evidence/falsification test | Consequence if false |
|---|---|---|---|---|
| A1 | Observable price/flow/participation sequences contain repeatable information about continuation versus collapse. | RL cannot create edge from indistinguishable states. | Natural-frequency chronological performance and conditional state/action value stability. | No policy using these inputs can work reliably; add genuinely new information or stop. |
| A2 | Useful evidence appears while meaningful upside remains. | Perfectly identifying a runner after expansion is untradeable. | Measure post-activation attainable upside and policy capture by activation delay. | Redesign funnel/data source for earlier attention. |
| A3 | The funnel has sufficient recall and activates early enough. | Anything never activated is invisible to the agent. | Audit known runner campaigns and activation timing without selecting training examples by outcome. | Loosen/redesign funnel or extend cheap monitoring. |
| A4 | A $500 action has negligible or reconstructable impact. | Exogenous replay enables counterfactual actions. | Calculate pool-curve impact at every proposed fill. | Use endogenous impact model and restrict size; simple counterfactual replay becomes biased. |
| A5 | One-second state updates retain material information. | Over-aggregation can erase burst fingerprints. | Compare causal event-level diagnostics with one-second materialization. | Use event-based encoder or finer buckets. |
| A6 | Thirty-second action opportunities are fast enough. | A slower clock may surrender moves; a faster one may chase noise. | Predeclared 15/30/60-second development ablation. | Change cadence and version the environment. |
| A7 | Five exposure levels are sufficient for v1 learning. | Discrete control sacrifices sizing precision. | Examine value discontinuities and repeated oscillation between adjacent levels. | Add levels or test continuous SAC. |
| A8 | Log-equity growth aligns with the economic objective. | Reward defines the learned behaviour. | Compare runner capture, ruin, terminal wealth, and drawdown across predeclared utility variants. | Change utility before final test; never tune retrospectively on holdout. |
| A9 | Little/no discounting is trainable. | Heavy discounting creates an unintended scalp preference. | Learning stability and long-run credit assignment on development campaigns. | Use time-aware near-one discount or return decomposition. |
| A10 | Mark-to-market rewards do not make volatility intolerable to the learner. | Winners oscillate abnormally. | Check whether held winners are cut despite positive future value; compare n-step targets. | Improve multi-step/distributional credit assignment, not arbitrary hold rules. |
| A11 | Prioritized rare-sequence replay can teach runners without making them appear common. | The positive tail is scarce. | Importance-weighted loss audits and natural-prevalence evaluation. | Redesign replay sampling or collect more runner campaigns. |
| A12 | Bundle point estimates can be computed consistently enough, using the same causal procedure live and in replay, to improve decisions. | Incorrect concentration inputs can dominate decisions. | Transaction-level provenance audit, known-launch spot checks, and bundle-feature ablation. | Repair or remove bundle inputs; never substitute zero after a technical failure. |
| A13 | Behaviour learned from recent campaigns transfers forward long enough to use. | Regime drift can destroy edge. | Rolling chronological evaluation and frozen-policy live paper results. | Shorter training window, continual adaptation, or no stable deployable policy. |
| A14 | Pool price and fill reconstruction are accurate during rugs and inactivity. | Optimistic exits can fabricate profitability. | Inspect worst fills against raw pool state and no-trade gaps. | Repair simulator before interpreting any return. |
| A15 | Keeping unrelated PnL out of the coin policy avoids harmful cross-talk. | The coin's quality should not depend on an unrelated loss. | Phase-1 isolation; later portfolio layer evaluated independently. | Introduce only causal common-regime context, not raw win/loss superstition. |
| A16 | A five-minute continuous period below $70K is a valid structural-death boundary. | It terminates attention and forces liquidation. | Audit recoveries following the boundary on development data. | Adjust retirement controller, never hide the miss. |
| A17 | Empty seconds, stale price, and transport outages can be distinguished reliably. | Confusing them fabricates inactivity signals. | Heartbeat/checkpoint reconciliation against raw stream. | Quarantine affected intervals/campaigns. |
| A18 | The agent can learn from live capture plus repeated replay before the regime changes. | Pure one-pass online RL is too sample-inefficient. | Learning curves by data age and replay count. | Increase capture breadth, pretrain representations, or shorten adaptation cycle. |

---

## 14. Explicitly decided design choices

| Decision | Status | Rationale |
|---|---|---|
| One coin policy first | Decided | Learn individual trade management before portfolio allocation. |
| $500 standardized paper equity | Decided | User-selected working bankroll; actions remain economically interpretable. |
| Long/flat only, no leverage | Decided | Leverage is unavailable in this venue and out of scope. |
| Agent remains active while flat | Decided | It must learn missed entry, patience, exits, and re-entry. |
| Exit does not terminate campaign | Decided | Prevents false training semantics and permits re-entry. |
| Five target exposures | Decided | Auditable initial action space. |
| Recurrent state | Decided | Order and persistence of events matter. |
| Distributional value learning | Decided | The return distribution is severely right-skewed. |
| Off-policy experience replay | Decided | Rare campaigns must be reused. |
| Natural-frequency final evaluation | Decided | Oversampling must not falsify prevalence. |
| One-second observation state | Initial v1 decision | Preserve fast structure at manageable compute. |
| Thirty-second action cadence | Initial v1 decision | Faster than one minute without per-swap action noise. |
| Log marked-equity reward | Initial v1 decision | Represents compounding and prevents unrealized-loss games. |
| No arbitrary churn penalty | Decided | Legitimate net-profitable scalping must remain possible. |
| Actual execution costs only | Decided | Avoid invented latency/slippage assumptions. |
| No missed-runner reward penalty | Decided | Use alternative replay trajectories and diagnostics instead. |
| Greedy live paper policy | Decided | Separates honest forward behaviour from training exploration. |
| Counterfactual exploration after retirement | Decided | Covers alternative actions without corrupting forward results. |
| Campaign-first replay sampling | Decided | Extra paths must not make one market campaign more prevalent. |
| 25 optimizer updates per campaign | Initial v1 decision | Prevents unlimited overfitting while allowing bounded reuse. |
| $70K for five continuous minutes retirement | Decided | User-selected absolute structural floor. |
| Thirty minutes without meaningful volume retirement | Decided | Meaningful means rolling five-minute total executable swap volume reaches max($10K, 0.5% of market cap). |
| Resurgence requires new funnel activation | Decided | Retired coin cannot self-reactivate from a price tick. |
| Bundle point estimates required, no confidence input | Decided | Use the best causal estimate; estimator failure is an infrastructure error, not zero bundle supply. |
| No other-coin PnL input | Decided | Avoid unrelated risk superstition. |
| Four-minute model/dataset obsolete | Decided | Fixed verdict is no longer the problem. |
| Old supervised model not central | Decided | Sequential policy replaces probability-to-rule execution. |

---

## 15. Unresolved questions that block a trustworthy v1

These are real ambiguities. A future agent must not silently invent answers.

1. **Funnel contract:** retain the current permissive activation values for v1
   or revise them before full-campaign collection begins.
2. **Bundle estimator implementation:** exact wallet/time/slot attribution and
   transfer tracking that produces the required causal point estimates.
3. **Executable valuation:** exact conservative valuation when a token has a
   mark but no sellable route.
4. **Discount factor:** exactly 1.0 for bounded episodes or a predeclared
   time-aware value extremely close to one for numerical stability.
5. **Recurrent replay parameters:** burn-in and learning sequence lengths.
6. **Risk selection from quantiles:** choose by mean log return initially or use
   a lower-tail-aware utility. Do not invent this after seeing test results.
10. **Data retention:** how long full raw payloads remain internal before
    verified external archival; normalized swaps alone are not yet proven
    sufficient for future feature revisions.

Only the first five materially affect collection semantics. Ordinary model
hyperparameters can be selected later on a development set.

---

## 16. Training protocol

### 16.1 Environment contract

Every replay transition contains:

```text
campaign_id
mint
event_time
observation_vector
observation_availability_mask
recurrent_sequence_context
current_exposure
action_target_exposure
fill_result
fees_and_impact
next_marked_equity
log_equity_reward
termination_flag
termination_reason
raw_provenance/reference
feature_contract_version
environment_version
```

### 16.2 Learning loop

1. Capture complete live paper campaigns.
2. Materialize deterministic one-second causal sequences.
3. Insert whole sequences into a durable replay index.
4. Sample campaign-balanced contiguous chunks with burn-in.
5. Prioritize informative/high-error sequences while correcting bias.
6. Update recurrent distributional Q network.
7. Update the target network on a predeclared schedule.
8. Evaluate greedily on later untouched campaigns.
9. Save immutable model, optimizer, replay-manifest, scaler, feature contract,
   code revision, random seed, and metrics.

### 16.3 Counterfactual augmentation

Because the market path is exogenous at the assumed size, create alternative
one-step transitions for each target exposure where executable. Do not pretend a
fill existed when the pool could not execute it. Multi-step action paths are
sampled and learned through bootstrapping rather than exhaustively enumerated.

### 16.4 Exploration

Exploration is permitted only in simulation/live paper. Never deploy a randomly
exploring learner with real funds. The greedy evaluation policy receives no
exploration bonus and must remain reproducible.

### 16.5 Exact v1 data-to-agent procedure

The market data is action-neutral at the standardized $500 paper size: the
agent's simulated trade does not change the recorded future market path. This
makes each completed campaign a reusable environment, not merely one recorded
trade. Training can run continuously during live paper collection and can also
run later on rented GPU hardware. In both cases, new transitions enter a
persistent experience-replay buffer and the learner repeatedly samples old and
new sequences. It must not update once from only the newest correlated
observation; that would be unstable and would rapidly forget older campaigns.

For every funnel activation:

1. Start one campaign. If Jupiter and the graduate monitor find the same mint,
   first activation owns it and no duplicate campaign is created.
2. Initialize the recurrent state cold and attach only the funnel snapshot that
   was genuinely available at activation. Detailed collection starts here.
3. Persist every relevant swap and pool-state change from activation through
   retirement, including while the policy is flat and after it sells.
4. Materialize immutable one-second causal frames plus availability/outage
   masks under a versioned feature contract.
5. End the campaign after market cap remains below $70,000 for five continuous
   minutes, or after thirty continuous minutes without meaningful volume as
   defined in Section 5.3.
6. Store the raw evidence reference, materialized sequence, source, timestamps,
   pool identities, retirement reason, and hashes in a campaign manifest.

The local collector materializes compact training shards containing one-second
feature vectors, executable price/liquidity, action boundaries, timestamps,
campaign boundaries, and bundle point estimates. A rented GPU receives those
compressed shards, their manifests/splits, and the training code. It does not
need the full transaction payload archive. Raw payloads remain local or in the
verified archive so features can be rebuilt when necessary.

Pool state and trade flow are different facts. Every transaction that changes
the watched pool's reserves updates price, liquidity, and executability, but it
contributes to buy/sell flow only when token and quote reserves move in opposite
directions as a swap. Liquidity additions, withdrawals, and drains must never
be fabricated as trades. A zero-reserve drain produces a zero mark and no
executable exit. Live causal heartbeats advance only when a confirmed Solana
slot is delivered through LaserStream; process uptime alone cannot certify an
interval while the stream is reconnecting.

#### GPU data-portability invariant

Raw Solana transaction payloads are never a required input to GPU training.
Transaction decoding and causal feature construction happen locally. Cloud
training consumes only immutable, compressed numerical trajectory shards plus
their schemas, chronological split manifests, hashes, and training code. A
rough uncompressed payload estimate is:

```text
feature_count * 4 bytes * campaign_seconds
```

For example, 150 float32 features require about 2.2 MB per campaign-hour before
compression, excluding small metadata overhead. Raw transactions remain an
audit/re-materialization source rather than a repeatedly uploaded training set.

During development, the paper-only live policy is a frozen greedy copy of the
weights available when each campaign activates. It does not explore or update
mid-campaign. After retirement, that unseen result is frozen before the
campaign and its counterfactual paths may enter training.

At replay reset, isolated equity is $500 and exposure is zero. The recurrent
market state is advanced once per one-second frame. At every 30-second action
boundary, the agent chooses one target exposure. The environment executes only
the difference from current exposure at the first causally available price,
then marks equity throughout the next interval. Selling does not end replay.

After retirement, the environment replays all five constant-exposure paths and
three seeded sticky-random paths over the unchanged exogenous market sequence.
It retains every generated path rather than selecting the best one. This is
bounded counterfactual augmentation, not enumeration of every possible
lifetime action tree. Longer consequences are learned by bootstrapping and
repeated sequence replay.

### 16.6 Initial v1 network and optimizer contract

Use these as recorded starting engineering values, not claims about market
truth. They may be changed only from training/development evidence, never from
the final test:

- per-second feature encoder: two-layer MLP, 128 hidden units, SiLU activations;
- recurrent core: one 256-unit LSTM layer;
- position state: separate small encoder, joined after the recurrent market
  core so entry-price anchoring cannot dominate market memory;
- value head: dueling quantile Q head, five actions, 51 quantiles per action;
- recurrent burn-in: 120 seconds;
- learning unroll: 600 seconds, with losses only at 30-second action boundaries;
- multi-step target: initially ten action intervals, or five minutes;
- discount factor: 1.0 for the bounded campaign;
- loss: quantile Huber loss with no reward clipping;
- optimizer: AdamW at 0.0001;
- batch: 32 sequence chunks initially, reduced only for measured VRAM limits;
- gradient-norm clipping: 10;
- target network: hard update every 2,000 optimizer steps;
- replay: whole-campaign-balanced sequence sampling, mixed with TD-error
  prioritization and importance correction;
- recovery checkpoints: every 100 optimizer updates, plus a checkpoint before
  each newly validated live episode is admitted; retain a rolling recovery set;
- archival checkpoints: every 10,000 optimizer updates plus best development
  checkpoint;
- reproducibility: five final independent random seeds.

Training action coverage comes from complete fixed-exposure and sticky-random
counterfactual paths after each campaign retires. Live evaluation is always
greedy and deterministic. Never use reward clipping, a positive-trade bonus, a
missed-runner penalty, hindsight-selected replay paths, or future outcome labels
as network inputs.

### 16.7 Staged training run

1. **Correctness stage:** hand-calculated unit tests and synthetic campaigns
   with known optimal actions. No real-market claim is possible here.
2. **Overfit stage:** deliberately fit 10-20 real campaigns. Failure to overfit
   means the state, reward, recurrence, or learning implementation is broken.
3. **Pilot stage:** train one seed on the training period for 1-3 GPU hours.
   Measure environment throughput, optimizer throughput, VRAM, action collapse,
   TD errors, reward scale, and validation behaviour.
4. **Development stage:** compare a deliberately small set of predeclared
   variants. Initially vary only recurrent width, replay/unroll length,
   multi-step length, and learning rate. Use successive halving rather than a
   large grid.
5. **Seed stage:** train the selected contract from scratch with five seeds.
   Selection is based on aggregate development performance and stability, not
   the luckiest seed.
6. **Frozen-test stage:** freeze code, feature contract, scalers,
   hyperparameters, and checkpoint-selection rule. Run each seed once on the
   untouched chronological test period with natural campaign frequency.
7. **Frozen-live stage:** run the selected greedy policy paper-only on newly
   arriving campaigns without updating it. This is the first true forward
   confirmation. Online adaptation, if later added, begins only after this
   frozen cohort is closed.

### 16.8 Minimum data milestones

Do not confuse the ability to start training with enough evidence to claim
edge:

- 200 complete campaigns: pipeline/mechanics work only;
- 1,000 complete campaigns: first learning and failure-mode investigation;
- roughly 5,000 complete campaigns across multiple dates: credible development
  begins, subject to the actual tail frequency;
- final evidence: the untouched test block should contain at least 30
  independently activated extreme-upside opportunities as an evaluation
  diagnostic. If the rate is 1%, this alone implies roughly 3,000 test
  campaigns and materially more training campaigns.

These upside cases are not classifier labels and are not oversampled in the
test. The minimum exists because ten rare outcomes cannot establish whether
runner capture is repeatable or luck.

---

## 17. Evaluation and falsification

### 17.1 Splitting

- Split chronologically by campaign activation time.
- Never randomly mix seconds or chunks from one campaign across splits.
- Keep all versions of a mint together in a whole-mint sensitivity audit.
- Freeze an untouched later test period before tuning.
- Use rolling forward tests after enough calendar coverage exists.
- Do not call one chronological split walk-forward.

### 17.2 Baselines

The RL agent must beat simple, freshly implemented baselines on the identical
environment:

- always flat;
- enter one fixed exposure at activation and hold until retirement;
- enter and exit after fixed durations chosen before the final test;
- simple price/volume trend following with no old trained model;
- recurrent direct-policy network trained end-to-end on the same monetary
  objective, as a non-RL challenger.

Old LightGBM probability thresholds are historical diagnostics, not the hurdle.

### 17.3 Primary metrics

- compounded terminal equity or mean campaign log growth;
- natural-frequency total return;
- maximum drawdown;
- probability/count of ruin or near-total loss;
- median and lower/upper quantiles of campaign return;
- exposure and turnover;
- fees paid;
- number and duration of positions;
- percentage of campaigns traded;
- concentration of total profit in the largest winners;
- performance by date/regime and across random seeds.

### 17.4 Runner-preservation diagnostics

These are diagnostics, not training labels:

- attainable upside after activation;
- fraction of attainable upside captured;
- exposure during the largest positive legs;
- time/exposure surrendered before large continuation;
- pullback depth tolerated on eventual winners;
- late additions that converted winners into losses;
- re-entry quality after premature exits.

### 17.5 Failure conditions

Do not call the system successful if:

- gains disappear on later chronological campaigns;
- returns depend on one or two coins;
- natural-frequency results are negative while balanced replay looks good;
- performance varies wildly across random seeds;
- fills are unavailable at quoted prices;
- the policy exploits missing data, end-of-file markers, timestamp artifacts,
  symbols, mint identities, or collector outages;
- it only recognizes moves after attainable upside is gone;
- it beats flat but not trivial trend-following baselines;
- it survives only through a reward-clipping artifact;
- bundle availability reveals the data era;
- results require looking at the final test repeatedly.

### 17.6 Exact chronological evaluation procedure

After enough complete campaigns exist, freeze time boundaries before training:

- oldest block: training and replay;
- following block: development, early stopping, architecture selection, and
  reward/utility comparison;
- newest block: sealed final test;
- primary split is strictly by campaign activation time;
- report a second sensitivity result that keeps every campaign from one mint
  in one split, revealing mint-specific memorization;
- fit feature scalers and missingness statistics on the training block only.

The frozen greedy agent starts every test campaign flat with standardized $500
isolated equity, sees only causal state, acts every 30 seconds, and continues
through retirement. It receives no exploration and no learning updates. All
baselines use the identical campaigns, action times, fills, costs, and
retirement rules.

Report results per campaign because phase 1 has no portfolio allocator. A
combined real bankroll curve would require rules for simultaneous campaigns and
capital contention that this agent deliberately does not yet solve.

For the test block, report:

- mean campaign log return and total standardized arithmetic PnL;
- median, 5th, 25th, 75th, 95th, and 99th percentile campaign returns;
- worst campaign, near-total losses, and unexecutable exits;
- within-campaign maximum drawdown and profit giveback;
- percentage of campaigns traded, average exposure, holding time, action
  changes, and execution cost;
- profit contribution from the largest 1, 3, 5, and 10 winners;
- results with each of those winners removed, as concentration diagnostics, not
  an automatic requirement that the right-skew strategy remain profitable;
- attainable-upside and capture diagnostics for the top 10%, 5%, and 1% of
  campaign opportunities;
- losses on rugs/manufactured churn and returns on ordinary non-runners;
- results by date, activation source, market-cap band, liquidity band, and data
  completeness;
- day-block-bootstrap uncertainty intervals so thousands of correlated seconds
  are not falsely treated as independent samples;
- all metrics for every seed, plus their median and range.

Run robustness checks without retraining: delayed action/fill timestamps,
higher-than-observed execution costs, removal of bundle fields, activation-time
jitter, incomplete-data cohorts, and exclusion of the largest winner. These are
stress tests; the original frozen result remains visible.

The agent has demonstrated research evidence of edge only if, on the sealed
natural-frequency block, it beats always-flat and the predeclared simple
trading baselines after executable costs, the result is not a single-seed
accident, and the advantage is not explained by leakage, nonexistent fills, or
one corrupted campaign. Deployment additionally requires acceptable total-loss
and drawdown behaviour plus reproduction in the frozen forward live-paper
cohort.

---

## 18. Compute plan and cost envelope

### 18.1 What requires a GPU

Live state construction and inference should run on the existing machine. GPU
compute is primarily for repeated recurrent replay training. The first network
should fit comfortably within 24 GB of VRAM unless sequence batches or the state
encoder become unnecessarily large.

### 18.2 Recommended first compute

Do not buy a workstation before profiling the environment. Rent one CUDA GPU:

- RTX 4090, 24 GB: appropriate first choice;
- RTX 5090, 32 GB: faster/more headroom if availability is good;
- A100, 80 GB: only if sequence batches demonstrably exceed consumer VRAM;
- H100/H200/B200: unjustified for v1.

Runpod's posted September 2026 Secure Cloud rates are approximately:

| GPU | VRAM | Approx. USD/hour | 100 GPU-hours | 500 GPU-hours |
|---|---:|---:|---:|---:|
| RTX 4090 | 24 GB | $0.69 | $69 | $345 |
| RTX 5090 | 32 GB | $0.99 | $99 | $495 |
| A100 PCIe | 80 GB | $1.39 | $139 | $695 |
| H100 PCIe | 80 GB | $2.89 | $289 | $1,445 |

Storage, persistent volume, and egress are additional. Rates change; verify at
launch. Source: <https://www.runpod.io/pricing>.

The initial benchmark should run 1-3 hours on a 4090 to measure transitions per
second and VRAM. Only then estimate a full run. Do not promise GPU-hours without
a profiler result.

A realistic preliminary envelope for this small recurrent network is:

- correctness/overfit runs: under one to two GPU-hours total;
- one serious training seed: roughly three to eight GPU-hours;
- five-seed confirmation of one selected configuration: roughly 15-40
  GPU-hours;
- limited development search plus final seeds: plausibly 40-120 GPU-hours in
  total, not 100 hours for every run.

Those are planning estimates until the profiler exists. Campaign collection,
feature auditing, simulator correctness, and waiting for rare forward outcomes
will likely consume far more calendar time than GPU training. An H100 is not
automatically faster in proportion to its price for this workload: a modest
LSTM may be limited by environment construction, storage, or CPU-to-GPU input.

### 18.3 Local rig if repeated use later justifies it

Practical single-GPU specification:

- NVIDIA RTX 4090 24 GB or RTX 5090 32 GB;
- 64 GB RAM minimum, 128 GB preferred for replay preprocessing;
- modern 12-16 core CPU;
- 2-4 TB fast NVMe scratch;
- Linux/CUDA preferred for ecosystem compatibility;
- adequate cooling and power; NVIDIA specifies 575 W board power and a 1,000 W
  system supply for the RTX 5090.

NVIDIA lists 32 GB GDDR7 for the 5090:
<https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5090/>.

As of 2026-09-02, a Canadian tracker reported the lowest available new RTX 5090
near CA$5,999. A complete workstation would therefore exceed CA$7,000. At that
price, renting is the rational v1 choice unless utilization becomes sustained.
Current tracker: <https://gpuprix.com/gpus/geforce-rtx-5090?show=listings>.

### 18.4 Resource scaling

The action tree is not enumerated. Compute scales approximately with:

- number of stored seconds/sequences;
- replay passes and sampled chunk length;
- recurrent width/layers;
- batch size;
- number of quantiles and actions;
- number of seeds and ablations.

Five discrete actions add a small output-head cost, not a fivefold universe. The
largest avoidable cost would be treating every manufactured swap as a separate
action opportunity. One-second observation and 30-second action separation
prevents that.

---

## 19. Current repository/process snapshot

Snapshot checked 2026-09-02 at approximately 23:16 EDT:

- launch agent `com.killtrenches.strategy4-entry-collector` was running;
- process `strategy4_live_paper` PID was 79689;
- current run had started 2026-09-02 05:59 EDT;
- `data/entry_evaluation_model_v1/live/collector.sqlite` was still updating;
- the database was approximately 462.5 MB;
- logs showed active Jupiter radar pulses, Pump.fun graduate evaluation, exact
  flow traffic, and bundle fingerprint writes;
- launchd reported prior restarts and a historical last exit code of 1, so
  running state must always be verified rather than assumed.

This process has not been converted to the RL full-campaign contract. Do not
misdescribe it as the new RL collector or training environment.

The git worktree is extensively dirty. Many supervised and collector files are
modified/untracked. Do not use `git reset --hard`, `git clean`, broad checkout,
or destructive deletion.

---

## 20. Build sequence for a fresh agent

### Gate 0: protect evidence

- Inspect git status and current process state.
- Do not stop the existing live collector without an explicit migration plan.
- Do not delete old supervised files or data.
- Create the separate `rl_trader` and `data/rl_coin_agent_v1` namespaces.

### Gate 1: freeze the data/event contract

- Define the one-second schema and availability masks.
- Audit one real campaign from raw swap to one-second state.
- Prove historical replay and live builder emit identical semantics.
- Prove outage is not encoded as inactivity.
- Validate bundle fields or exclude them from v1.

### Gate 2: implement deterministic environment

- Reproduce target-exposure fills and marked equity.
- Test pullback/recovery reward cancellation.
- Test add/reduce/exit/re-entry accounting.
- Test no-liquidity and total-loss paths.
- Test five-minute-below-$70K retirement.
- Test that exit does not end the episode.
- Test that other-coin PnL cannot enter state.

### Gate 3: implement transparent baselines

- Always flat.
- Fixed exposure and hold.
- Simple trend following.
- Confirm environment PnL manually on several real campaigns.

### Gate 4: implement recurrent distributional Q agent

- Sequence replay with burn-in.
- Five exposure actions.
- Quantile value output.
- Target/Double-Q logic.
- Prioritized replay with correction.
- Immutable checkpoints and deterministic evaluation.

### Gate 5: smoke test learning mechanics

- Use synthetic trajectories where the optimal action is known.
- Verify it learns to hold a noisy winner rather than every dip.
- Verify it exits a collapse.
- Verify it does not hide unrealized losses.
- Verify flat remains possible.
- Verify counterfactual replay teaches missed exposure without a hindsight
  reward term.

Synthetic tests prove mechanics only, never market edge.

### Gate 6: live-paper capture and repeated replay

- Activate from the external funnel.
- Record complete campaigns.
- Run exploratory paper behaviour.
- Train repeatedly from durable live sequences.
- Preserve natural campaign frequency in evaluation.

### Gate 7: chronological evidence

- Freeze policy and feature contract.
- Evaluate on later campaigns.
- Compare multiple seeds and simple baselines.
- Report concentration, drawdown, ruin, runner capture, and fill validity.
- Reject the approach if edge does not survive.

### Gate 8: later work only

- continuous SAC challenger;
- portfolio allocator;
- simultaneous coins;
- shared market-regime state;
- real-money shadowing and tightly controlled deployment.

---

## 21. Research references and what is transferable

- **Deep Momentum Networks:** direct recurrent policy output and optimization of
  trading performance are transferable; its futures universe, volatility
  scaling, symmetric long/short actions, and plain Sharpe objective are not.
  <https://arxiv.org/abs/1904.04912>

- **R2D2:** recurrent agents can learn from prioritized sequence replay, but its
  distributed Atari scale and hyperparameters should not be copied blindly.
  <https://openreview.net/pdf/387fb2fcee8f74c53cf707a9856f40c458f33933.pdf>

- **Quantile Regression Distributional RL:** model return distributions instead
  of only mean value; especially relevant to rare extreme upside and severe
  downside. <https://ojs.aaai.org/index.php/AAAI/article/view/11791>

- **Prioritized Experience Replay:** reuse informative experiences more often;
  sampling correction and natural-frequency evaluation remain mandatory.
  <https://arxiv.org/abs/1511.05952>

- **Soft Actor-Critic:** credible later off-policy continuous-action challenger,
  not the initial discrete agent. <https://arxiv.org/abs/1801.01290>

These papers supply methods, not evidence that Pump.fun markets are predictable
or that this policy will be profitable.

---

## 22. Non-negotiable cautions

- Never call the four-minute dataset the RL training corpus.
- Never treat a future runner label as a policy input.
- Never use another coin's PnL as a coin-quality signal.
- Never terminate an episode merely because the agent exited.
- Never turn missing history into zero activity.
- Never let the agent see completed future buckets or future normalization.
- Never balance the final evaluation set.
- Never report replay MFE as captured PnL.
- Never fill an exit at a price where no executable liquidity existed.
- Never claim that rare-runner oversampling changes their natural probability.
- Never optimize repeatedly against the final test dates.
- Never interpret one successful seed or a few spectacular coins as edge.
- Never let an exploratory policy control real funds.
- Never delete raw evidence because its current model has been abandoned.
- Never assume RL produces signal merely because it can learn complicated
  behaviour.

---

## 23. Compact handoff

The supervised probability and four-minute Entry Evaluation paths are retired as
the central intelligence. Build a clean one-coin recurrent RL environment from
complete causal campaigns. The funnel wakes the agent; it receives one-second
state updates and may change among five long-only exposure levels every 30
seconds. It remains active while flat and after exits. Five continuous minutes
below $70K retires the campaign; a later full funnel activation creates a new
resurgence episode.

Train a recurrent distributional Q agent through off-policy prioritized sequence
replay. Primary reward is marked log-equity growth after actual executable costs,
with minimal/no discounting, no arbitrary churn penalty, no missed-runner
penalty, and no other-coin PnL. Preserve rare runners in training through
corrected prioritized replay, but grade at natural frequency on chronological
unseen campaigns. Use cloud RTX 4090-class compute first. Keep old raw data and
collection plumbing, but isolate all new source and artifacts under the RL
namespace. The most important unresolved items are inactive-above-$70K campaign
retirement, exact funnel freeze, bundle estimator implementation, exploration,
and unexecutable valuation. The agent begins cold at funnel activation; there is
no fabricated ten-minute prehistory. Live paper runs may train the development
policy through a persistent replay buffer, while frozen later campaigns provide
the unbiased evaluation.

---

## 24. V2 implementation update — 2026-09-04

The first v1 live paper agent was stopped. Its checkpoints and evidence remain
preserved, but it is no longer making decisions or training. The independent
collector remains live and continues adding causal market data to
`data/rl_coin_agent_v1/live/collector.sqlite`.

The v1 learning algorithm was not retained as the primary development path. Its
diagnostic evidence showed that it often reduced losses versus permanent full
exposure but missed every profitable full-hold campaign in the first honest
sample. It also had raw unscaled inputs, excessive updates per newly admitted
campaign, slowly refreshed targets, weak fixed/sticky counterfactuals, and
automatic promotion of the newest checkpoint. Those are implementation flaws,
not proof that the market contains or lacks edge.

The isolated `rl_trader/v2/` learner uses recurrent PPO with a shared actor,
critic, and future-path representation. It still makes one exposure decision
every 30 seconds from continuously accumulated one-second state. Its only
trading reward is log marked-equity change. Future 30-second, 2-minute, and
5-minute terminal return, maximum upside, and maximum downside are auxiliary
training targets; they are not labels that dictate actions and never enter the
live input state. They depend only on recurrent market state, not the agent's
position, and a horizon cut short by campaign retirement is excluded from that
target's loss instead of being misrepresented as a complete future.

V2 deliberately adds:

- training-only robust feature scaling;
- stored recurrent states so truncated training chunks retain the policy's
  actual earlier campaign context;
- early replay emphasis on rare high-upside and severe-loss campaigns, annealed
  back to the natural campaign distribution;
- immutable trajectory hashes and fresh run directories;
- validation-only checkpoint selection;
- equal initial action logits with deterministic ties resolving to flat, making
  the untrained checkpoint an explicit always-flat baseline;
- an explicitly locked final chronological test set;
- reporting of policy return on campaigns that actually contained large
  intraperiod upside, rather than calling only profitable buy-and-hold endings
  “opportunities.”

The first 100-iteration PPO development run did not beat flat. Its final policy
selected 25% exposure at every validation decision and lost 17.34% on average.
It captured none of five validation campaigns that contained an executable
single-trade gain of at least 50%. The saved trading checkpoint therefore
remained the iteration-zero flat policy.

The same run's auxiliary market head did show limited causal ranking signal. On
validation, its five-minute maximum-upside forecast had 0.63 Pearson correlation
with the realized path and 14% lower absolute error than a zero forecast. The
top predicted decile contained 22.3% average log-upside versus 5.8% across all
decision states and recovered 51% of the actual top-upside decile. These are
correlated within-campaign observations and are not independent evidence of
edge, but they justify testing whether a fresh policy can use the learned
forecasts directly. That follow-up transfers only the market encoder, recurrent
state, and auxiliary head. Fresh actor/critic heads receive a detached causal
market state and detached forecast values; trading gradients cannot rewrite the
forecaster merely to justify their actions. The forecasting loss remains the
only gradient into the market representation. Optimizer weight decay is set
explicitly to zero so it cannot silently alter detached representation weights.

That separated PPO follow-up was stopped at iteration 20. Probability-weighted
exposure correlated -0.86 with predicted five-minute upside and -0.55 with
realized upside, while validation remained negative. Continuing the run would
have spent compute reinforcing the wrong mapping. The evidence now favors an
off-policy value learner that repeatedly compares counterfactual action paths on
each immutable exogenous campaign, while retaining the causal forecaster as a
state representation. This is a proposed next learner, not a claim of solved
edge.

The initial frozen corpus contains 142 complete retired campaigns. Chronological
and mint-disjoint partitioning retained 99 training, 14 validation, and 12
provisional holdout campaigns; 17 later repeat-mint campaigns were excluded to prevent the
same coin from crossing partitions. The validation slice contains three
campaigns with at least 50% mark upside and one above 100%, although all 14 end
negative under continuous full exposure. That is a legitimate dynamic timing
challenge. It must not be “fixed” by moving winners into validation or balancing
the evaluation distribution.

This is a development experiment, not a deployable policy. The first preparation
pass exposed aggregate future-outcome composition for the 12 holdout campaigns.
No policy was tested on them, but they cannot honestly be called perfectly
blind. The preparation code now suppresses all future-derived test audits, and
later live campaigns will form the genuine final cohort after architecture,
reward, action interval, and model-selection rules are frozen. Further collector
campaigns should be synced into a later versioned corpus rather than silently
changing this split.

Post-audit status: this 142-campaign corpus is retained only as a development
artifact because its source collector was `swap-only-v1`. It did not preserve
reserve-only pool mutations and therefore cannot safely teach or evaluate rug
execution. The replacement robust corpus is versioned separately under
`data/rl_coin_agent_v3/` and requires pool-state-aware evidence before a
trajectory is admitted. No result from the older corpus is evidence of edge.
