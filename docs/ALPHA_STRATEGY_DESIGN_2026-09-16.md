# Alpha: research rationale, forecasting design, and trading-system specification

**Document date:** September 16, 2026, America/Toronto.  
**Repository:** `/Users/ibrahim/anon_code/kill_trenches`  
**Status:** Conversation-derived design and research plan, not an implemented or validated strategy.  
**Historical corpus:** Emerald.  
**Strategy name:** Alpha, explicitly chosen by the user.

**Latest task/context update:** [Section 40 onward](#40-september-30-update-current-authority-and-task-status)
records the September 30 search, user-requested stop, and frozen training replay.
Earlier sections are historical where superseded, particularly inputs, quiet-time
handling, currency units, and training mechanics. No training is currently authorized
to restart automatically.

## 1. Purpose and authority

This document consolidates the discussion leading to Alpha: the problem, previous approaches, data preparation, running context, model training, forecast outputs, decision-making, execution, evaluation, early-supply tracking, and relevant research. It preserves final choices separately from examples, recommendations, abandoned proposals, and unresolved implementation details.

For Alpha's design, the latest explicit choices recorded here supersede earlier suggestions in the conversation. Historical repository documents remain evidence about earlier work; their instructions to run experiments are not current instructions for Alpha.

Writing this document does **not** authorize training, acquisition, deployment, real-money trading, paid infrastructure, new monitoring, deletion of old experiments, or changes to running services. No Alpha model, predictive edge, or profitable backtest has been established in this discussion.

The old supervised-learning pipeline is retired; discussing a new supervised forecast model for Alpha does not mean restarting that pipeline. RL remains excluded.

## 2. The actual objective

Find repeatable, usable information in the evolving transaction history of highly speculative Solana coins, supporting profitable **spot-long** decisions after graduation. Permitted economic states are flat or long; actions may eventually include buying, holding, reducing, exiting, and re-entering. No shorting or leverage.

The desired result is profitability across ordinary opportunities and dates. It is **not** a requirement to profit on every coin, trade every coin, or remain invested continuously. Staying out is legitimate. A negative forecast can support avoiding an entry or reducing a holding; it does not authorize a short.

The user explicitly rejects dependence on rare runners rescuing repeated small losses. They described extreme winners as scarce, potentially only a few percent or less reaching a large market capitalization. That percentage was motivation, not a measured Emerald statistic. A high mean return driven by a tiny right tail is not enough.

The user is open to short and longer holding periods. Alpha has not been designated a scalping strategy. Its first forecast horizon is five minutes, which is neither a mandatory holding time nor a trade-frequency requirement.

There is no imposed lifecycle taxonomy. Bursts after launch, peaks, declining activity, quiet chop, and resurgences are observations and hypotheses—not mandatory stages through which every coin must pass. Do not hard-code a lifecycle map or select only dramatic windows.

## 3. Why earlier approaches did not settle the problem

The following distinguishes the user's interpretation from proven causal findings.

### Strategy 4 and Strategy 5

The user described both as attempts constrained by rigid rules, with Strategy 4 particularly focused on catching runners. Earlier repository history records threshold-based activity promotion, trend-following exits, late entries, exhausted spikes, and trade-offs between reacting to deterioration and cutting winners. We have not re-audited every Strategy 5 implementation detail here.

Lesson: adding more hand-written exceptions is not the objective. However, any trading system still needs a defined objective and constraints. An optimizer does not make all design choices disappear.

### Earlier supervised ML and boosted trees

The user previously tried forecasting or identifying runners, including a fixed four-minute entry observation scheme. They felt that sparse signal, rare targets, and dynamic trades undermined it. Some forecast-driven execution configurations also opened and closed many trades.

The current discussion does not establish whether the main cause was missing signal, selected windows, target definition, leakage, model capacity, calibration, execution logic, or some combination. Failure of that pipeline does not prove that boosted trees or supervised learning cannot work here.

### Activity-window selection

Earlier acquisition and modeling omitted portions of low activity. The user questioned whether this removed crucial context: a fresh burst after graduation and a burst following prolonged quiet can look similar locally but have different implications.

Lesson: retain continuous observations within the available coverage. Quiet periods are data; missing collection is a different condition.

### Reinforcement learning

RL was difficult to tune and understand, and the user explicitly wants no RL. Alpha does not resume old agents, reward experiments, Q-learning diagnostics, or policy deployments.

### What Alpha changes—and what it does not

Alpha proposes broader sequential context, a distributional forecast rather than runner selection, and an explicit holdings-aware decision layer. It remains supervised forecasting plus a trading policy to be designed. Better architecture cannot create information absent from the data.

## 4. Emerald: data scope and limitations

The local continuous-corpus README and September 9 consolidated handoff were read while preparing this document. They describe:

| Property | Documented scope |
|---|---|
| Graduation cohort dates | August 4–September 7, 2026 inclusive, America/Toronto: 35 calendar dates |
| Mints | 39,226 |
| Per-mint requested period | First up-to-12 hours after graduation, bounded by a frozen acquisition cutoff |
| Venue scope | Stored primary pool, not all venues |
| Transaction scope | Successful token-involving transactions within the request scope |
| Historical completion report | 291/291 parts; 250,096,682 archive records; 2,520,645 pages |
| Historical byte total | 412,615,154,715 bytes, approximately 412.62 GB decimal |
| Frozen cutoff | September 8, 2026 at 15:59:07 UTC, according to the handoff |

These are persisted acquisition facts, not a fresh audit of every external archive. Record totals are not globally deduplicated economic swaps. Completion of downloads does not mean every record is decoded, every price is valid, or the corpus is model-ready.

Local control directory:

`/Users/ibrahim/anon_code/kill_trenches/acquisition_sprint_20260907/continuous_first12h`

The historical archive location discussed was `/Volumes/Seagate Backup Plus Drive/ML/raw_day_shards`. Mount availability is not verified by this document.

Emerald does not by itself guarantee pre-graduation launch purchases, arbitrary wallet transfers, all wallet balances, failed transactions, other venues, or full lifetime histories. This is especially important for the early-supply feature.

Primary local references:

- `acquisition_sprint_20260907/continuous_first12h/README.md`
- `CONSOLIDATED_RL_HANDOFF_2026-09-09.md`

The latter contains obsolete RL design goals alongside useful acquisition evidence. Its RL objectives are not Alpha's instructions.

## 5. Raw transactions versus analysis observations

Raw records preserve evidence: signatures, slots, timestamps, account keys, signers, instructions, logs, fees, and pre/post balances where supplied. Decoding means interpreting those records into economic events, not inventing new observations.

Candidate decoded swap fields discussed include coin, pool, signature, transaction position, instruction/event order, side, token amount, quote/SOL amount, execution price, trader, and post-swap reserves when reliably available. Some are identifiers and audit fields, not model features.

A transaction can contain multiple swaps. Alpha's proposed sequential observation unit is the **swap**, retaining economically relevant order within a transaction. The initial-buyer cohort, by contrast, is explicitly defined using **buy transactions**, not necessarily fifteen individual swap instructions.

Account balances can help, but balances included in a transaction do not constitute a complete holder registry or a complete wallet portfolio. Liquidity reserve data must be interpreted according to the actual pool; raw physical reserve ratios and virtual-reserve pricing should not be conflated.

## 6. Preparation and cleaning principles

Preserve immutable raw archives. Build derived, auditable representations without deleting original evidence or genuine adverse outcomes.

Verify causal ordering using slots, transaction indices, and within-transaction instruction/event positions; use block time for clock-time placement. Timestamps alone do not uniquely order events. Archive pagination and interleaved acquisition pages are not sufficient proof of globally correct per-coin order. Missing order information should be flagged, not replaced by an arbitrary signature ordering.

Deduplicate raw transactions using appropriate identifiers, but preserve separate swaps inside a transaction with distinct event identities. Distinguish failed or unsupported decoding from a genuine absence of trading.

Price quality needs an explicit rule. Tiny or malformed swaps can generate extreme apparent prices; genuine crashes must not be clipped away as inconvenient outliers. Earlier experiments used a dust threshold, but that old threshold is not automatically adopted for Alpha. Price selection remains unresolved.

SOL is the agreed unit for volume and quote-side reserve measurements. USD conversion was discussed and is not required for the initial feature set. Token decimal handling, SOL/lamport conversion, and native SOL versus wrapped SOL normalization still need consistency.

Numerical scaling may be useful for a neural network. Scaling is different from time aggregation. Fit normalization and any learned transforms using training data only. Do not normalize a coin using its future maximum, full future volume, or end-of-history statistics.

Keep missing coverage distinct from inactivity. Later venue migration outside the captured primary pool must not be interpreted automatically as market death.

## 7. EDA before model selection

The assignment-related discussion introduced leakage, encoding, centering/scaling, high-cardinality variables, target encoding, dimensionality, imbalance, skew, heatmaps, and classification metrics. These are tools and concerns, not a checklist of transformations Alpha must use.

EDA should characterize feature distributions, scales, outliers, time gaps, activity concentration, missing coverage, and target-bucket frequencies by coin and date. Investigate whether observations and labels differ with age or recent flow without imposing lifecycle labels.

Do not automatically one-hot encode coin identities or wallet addresses into a huge feature set. Such identifiers can promote memorization. Target encoding, if ever considered, must avoid using future/test labels. It is not part of the agreed feature set.

Correlated features are not automatically bad. The question is whether a measurement adds robust predictive information beyond what is already supplied. Many redundant or weak features can increase overfitting, computation, and tuning opportunities. A huge transaction count is not the same as a huge independent sample count.

Heatmaps and correlations can describe relationships, not establish a causal trading edge. The user prefers a small interpretable starting set rather than hundreds of indicators.

## 8. Observation, forecast, and trading clocks

Three distinct choices were repeatedly clarified:

1. **Observation granularity:** swaps arrive as events; do not aggregate them into fixed candles for the proposed sequence model.
2. **Forecast update frequency:** the architecture can update on every swap. Production scheduling, batching, and any throttling remain implementation choices.
3. **Trading frequency:** a changed forecast does not force a changed position.

The forecast horizon is a fourth, separate clock: **five minutes ahead from the current observation**.

An earlier ten-second-bar proposal was replaced. Bucketing trades into intervals would discard order inside the interval. Comparing one-, five-, and ten-second aggregation was also an earlier suggestion, not the current agreed representation.

Candles can be useful summaries, but they are not required for numerical standardization or sequential learning. We are not reconstructing unfilled/cancelled order books as a prerequisite; the user intentionally scoped the discussion around recorded transactions.

### Silence

Elapsed time between swaps represents inactivity once the next swap arrives. No synthetic swap is required. If the system should reassess while no swap is arriving, it would need a separately defined timer-triggered decision or observation mechanism. That remains unresolved; periodic no-trade updates were discussed, not adopted as mandatory.

A stale last-trade price is an observation, not proof of an executable exit at that price.

## 9. The two kinds of context

Final terminology:

**Tracked context:** explicit measurements maintained by code. Their definitions are known and auditable.

**Learned context:** the recurrent model's internal state, a compressed representation of prior observations. Training determines what it retains, updates, and forgets.

The terms replace the less clear phrases “running summaries” and “previous memory.” Tracked context is actively supplied to the network alongside each new swap. It is not merely logged outside the model.

The motivating hypothesis is contextual dependence: the same 3-SOL buy may mean something different in a young coin with little prior flow than after prolonged chop and a large decline. Similarly, selling into a rising market and selling during a collapse need not have the same implications. These are hypotheses for the model to test, not manually assigned psychological labels.

## 10. Candidate feature set

### Per-swap measurements

| Measurement | Proposed meaning | Detail still needed |
|---|---|---|
| Buy/sell direction | Direction relative to the coin | Exact encoding |
| SOL amount | Quote amount of this swap | Consistent treatment of fees and SOL/WSOL |
| Price change | Change from previous valid observed price | Simple versus log return; valid-price rule |
| Elapsed time | Time since previous swap | Timestamp resolution and scaling |
| Quote-side reserve | Available pool quote liquidity after event | Supported pools and missing-data behavior |

Separate buy volume, sell volume, and trade count were in the earlier interval-based set. Under swap-level input, direction plus amount represent each trade and repeated events encode counts. Do not silently carry every superseded aggregate into the new feature list.

### Tracked context supplied with each swap

| Measurement | Definition at observation time |
|---|---|
| Age since graduation | Observation timestamp minus graduation timestamp |
| Cumulative SOL volume | Sum of post-graduation swap SOL amounts, buys and sells both positive |
| Return since start | Current valid price / first valid post-graduation price − 1 |
| Drawdown from observed high | Current valid price / highest valid post-graduation price so far − 1 |
| Initial cohort supply share | Tokens acquired in the first 15 successful buy transactions / token supply |
| Current cohort holdings share | Current balances of this mint in unique initial buyers and direct recipients / token supply |

The two cohort features require asynchronous historical enrichment and ongoing balance maintenance. Their readiness/coverage is additional metadata, not a zero value. Supply denominator policy must be explicit if supply changes.

This is roughly eleven core numerical/categorical inputs before masks and implementation details—not a frozen tensor schema. Data quality and readiness fields must not be omitted merely to preserve a feature count.

The cohort context reaches back to launch, whereas ordinary running market context starts at graduation. Alpha does not thereby claim to have observed the full pre-graduation price sequence through its GRU.

Position size is expected to be small enough that the user does not want a detailed market-impact reconstruction project. Liquidity can nevertheless matter predictively: identical-sized trades can have different effects at different reserve levels. Costs and exit feasibility cannot be assumed away when evaluating profits.

## 11. The twenty-swap example

Let `h20` be learned context after swaps 1–20. It is a vector of learned numbers, not a stored transcript. A vector of 32 numbers was an illustration, not an agreed hidden dimension. An LSTM would additionally maintain a cell state.

Suppose before swap 21 cumulative volume is 100 SOL, the initial price is 1, and the observed high is 2. Swap 21 trades 3 SOL at price 1.5. Updated tracked context includes:

- Cumulative volume: 103 SOL.
- Return since start: +50%.
- Drawdown from high: −25%.
- Updated age, plus available cohort measurements.

The model receives swap 21's measurements, tracked context through swap 21, and `h20`. It updates to `h21`, which feeds the forecast output layer.

Compact proposal:

`h_t = GRU(swap_features_t + tracked_context_t, h_(t-1))`

`probabilities_t = forecast_head(h_t)`

The `+` above means joining the inputs, not adding their numerical values. The exact output head is not implemented. Holdings are not part of the market forecast input in this design; they enter the decision layer later.

## 12. GRU, LSTM, trees, and why no architecture is guaranteed

GRUs and LSTMs are recurrent neural networks. They learn gates controlling updates and retention. Neither is reinforcement learning by itself. A GRU is generally simpler and has fewer parameters than an LSTM at the same hidden width; an LSTM has additional memory-control structure.

A **small GRU is the proposed first sequence baseline**, not a scientifically established winner for Emerald. An LSTM can be compared using the same inputs and task. Neither inherently understands elapsed clock time from event order alone; elapsed time must be supplied.

Long histories do not prove an LSTM will work better. Both can forget, and training chunk length affects the ability to learn long-range dependencies. Carrying a hidden state forward is not the same as backpropagating a learning signal through the entire coin history.

Trees remain a useful comparison using explicit lagged or summarized history. They do not automatically maintain recurrent memory. Sequence models should earn their extra complexity by beating matched baselines on unseen data. Transformers were discussed as another way to attend to supplied history, not chosen for the first experiment.

Tracked counters reduce the burden on learned memory: the model need not learn exact cumulative arithmetic or remember the precise historical maximum solely through hidden state.

## 13. Training across many coins

There is one shared set of model weights, with separate context for each coin.

For coin A, begin with empty learned context at graduation and fresh post-graduation counters. Process observations, forecast, compare forecasts with later outcomes, and update shared weights during training. For coin B, reset coin-specific state but retain the learned weights.

The analogy used was one analyst with a fresh notebook for each coin: experience carries over, the previous coin's notes do not. Training repeatedly visits many coins or batches; it does not permanently finish learning one coin before moving on forever.

In live use, each coin retains its own hidden state and tracked context. A swap on A does not update B's memory. Weights normally stay frozen until a separately managed retraining process. Exiting a trade should not erase market context for that coin.

Training must handle variable-length streams, chunk boundaries, resets, padding/masks if used, and reconstruction/carrying of prior context. These implementation choices remain open. A later chunk must not pretend to start at graduation if the live model would have seen earlier swaps.

## 14. Forecast contract: the agreed first task

At each eligible observation, estimate the probabilities of five **non-overlapping five-minute return buckets**. The user accepted these boundaries for the first test.

Let `P_t` denote the chosen valid current price and `P_(t+300)` the chosen future endpoint mark. The conceptual target is:

`R_5m = P_(t+300) / P_t - 1`

The price-marking convention is not yet finalized. SOL-denominated token returns are the natural candidate given SOL inputs and funding, but the return numeraire should be explicitly fixed in implementation rather than silently conflated with USD returns.

| Index | Descriptive label | Return interval |
|---|---|---|
| 0 | Large loss | `R < -0.20` |
| 1 | Moderate loss | `-0.20 <= R < -0.05` |
| 2 | Roughly flat | `-0.05 <= R < 0.05` |
| 3 | Moderate gain | `0.05 <= R < 0.20` |
| 4 | Large gain | `R >= 0.20` |

The output is five probabilities summing to 1 (or 100%). Exactly −20%, −5%, +5%, and +20% belong to the buckets whose lower boundaries they equal. Labels such as “roughly flat” describe these ranges; they do not mean economically risk-free or profitable after costs.

Illustrative output, not measured performance:

`[15%, 20%, 30%, 25%, 10%]`

This implies a 35% predicted chance of at least +5% by adding the last two buckets. A +12% realized outcome belongs only to bucket 3. By contrast, “at least +10%” and “at least +20%” are overlapping events and their probabilities cannot simply be added.

A bucket distribution does not give the exact probability of +10% or the exact expected return inside a bucket. It does not describe all paths leading to the endpoint. In particular, the lowest bucket combines moderately severe losses with near-total losses, and the highest combines ordinary large gains with exceptional runners. Do not assign arbitrary midpoints to the open-ended tails and call the result a validated expected return.

Candidate implementation—not an additional user decision: five output scores normalized with softmax, trained with a probabilistic classification loss such as cross-entropy. Loss weighting, calibration, and sampling remain to be selected. Reweighting classes can alter probability interpretation and must be evaluated accordingly.

## 15. Why five minutes, and what it does not imply

The user chose five minutes as the first forecast horizon and felt sub-minute or one-minute behavior would be harder. This is a preference and testable hypothesis, not evidence that predictability increases monotonically with horizon.

Earlier suggestions included 1/5/15-minute distributions and 10th/50th/90th percentiles. Those were replaced for the first test by a **single five-minute horizon with five buckets**. Do not silently train a multi-horizon or quantile model under the claim it is the agreed Alpha specification.

A five-minute horizon does not force a five-minute exit. A system may repeatedly reassess and hold longer, but each forecast still concerns only its current five-minute interval. Holding-period and exit behavior must be defined and backtested separately.

### Forecast revisions

At time 0, a five-minute forecast refers to time 5. At time 1, it refers to time 6 and is measured from a new starting price. A sign reversal alone does not establish inconsistency.

The illustrative example: price starts at 1 with a forecast of +50%, implying 1.50. A minute later price is 3 and the forecast is −60%, implying 1.20. The percentage forecast changed dramatically partly because the baseline changed.

If little changed in price or useful evidence, wild revisions may instead signal instability. Test whether revisions improve prediction of subsequent outcomes and whether acting on them improves results after costs. Smooth forecasts can be wrong; responsive forecasts need not create trading churn.

## 16. Endpoint versus path risk

Paths `1 -> 1.05 -> 1.10` and `1 -> 0.40 -> 1.10` have the same endpoint return, +10%, but very different interim exposure. The five-minute bucket target does not distinguish them.

A separate worst-decline forecast was proposed. The user preferred focusing on a distribution and did not adopt that additional output. Therefore a drawdown-prediction head is **not part of the agreed initial model**.

This limitation still matters in strategy evaluation: realistic decisions, risk constraints, available exits, and losses along the way cannot be inferred from endpoint buckets alone. A distribution of endpoint returns is not a distribution of whole future paths.

## 17. Decision layer versus execution

High-level flow:

`ordered swaps -> tracked and learned context -> five-minute bucket probabilities -> holdings-aware decision -> execution -> actual holdings update`

The forecasting model answers: **What might happen from here?**

The decision layer answers: **Given that forecast and our current position, is changing the position better than leaving it alone?** The user explicitly endorsed this framing.

Execution answers: **How do we carry out the required position change and reconcile the result?** It handles orders, fills, failures, pending orders, and account state. It should not invent the investment logic.

The user rejected interpreting “actionable forecast” as a direct model-issued action or target position. They want information that can be objectively evaluated against later outcomes and used in decision-making. A target position can still be an internal decision-to-execution interface, but it is **not the model's agreed output**.

Earlier illustrative fixed forecast thresholds such as “buy above +70%” were rejected as too naive. A more principled candidate compares feasible holdings using forecast information, costs, and risk preferences. It could be rules or mathematical optimization without a second learned agent. It still embeds assumptions and parameters.

The same forecast can lead to different actions when flat versus invested. A slightly weaker outlook need not justify paying to exit and re-enter. Conversely, a large adverse update should not be ignored merely to enforce smoothness.

Costs or a penalty for unnecessary position changes were proposed as ways to discourage churn. Their form and strength are not decided. Neither mandatory hold times nor threshold hysteresis have been approved as the final rule.

**Important unresolved gap:** five bucket probabilities do not uniquely specify expected P&L or tail-loss severity. Before choosing an expected-return/risk optimizer, define how it uses these probabilities without fabricating within-bucket outcomes. The words “distribution” and “optimizer” do not complete the strategy.

No position-sizing rule, risk utility, capital allocation, portfolio limits, exit rule, retraining schedule, or production trading cadence is finalized. No execution implementation is authorized by this document.

## 18. Forecast evaluation versus strategy backtesting

Forecast evaluation asks whether predictions match subsequent outcomes. It needs no trading rule. Strategy backtesting asks whether using those forecasts in a particular policy would have made money under realistic constraints.

Backtesting means replaying history as though live: reveal swaps up to the decision time, compute context, make a forecast and decision, simulate fills and costs using only subsequently available opportunities, update balances, and continue. Never fill at an already-past price simply because it appears in the input event.

Potential forecast diagnostics include probabilistic loss, calibration/reliability by bucket, and comparisons against simple baselines. Classification summaries discussed include accuracy, macro-F1, balanced accuracy, a confusion matrix, and per-class precision/recall/F1. These are useful diagnostics, not substitutes for probability quality or net trading performance.

Potential backtest diagnostics include net returns, drawdowns, turnover, exposure, trade frequency, loss tails, concentration by coin/date, and contribution of largest winners. The requirement to examine results without the largest winners is central, not optional presentation polish.

Training, tuning, and final testing should be chronological. Keep coin histories together for a clean unseen-coin evaluation; handle observations/labels overlapping time boundaries explicitly. Purge training targets extending into later evaluation periods. Reserve a final period and do not repeatedly tune against it.

Millions of adjacent observations with overlapping five-minute labels are not millions of independent experiments. Assess uncertainty and stability at coin/date or other appropriate dependent-data units. Highly active coins can dominate training if every swap is weighted identically; weighting/sampling remains a design question, not a license to omit quiet histories or oversample winners indiscriminately.

Realistic constraints include cash, concurrent holdings, fees, latency, fill availability, and failed execution. Small intended positions do not make disappearing liquidity or stale prices harmless.

If valid observations do not extend five minutes past a decision point, the label is censored or missing under a stated policy. Do not turn incomplete coverage into zero return, or assume terminal liquidation at the last recorded mark. Deal explicitly with the end of each 12-hour record.

Only after adequate offline evidence would paper trading be a sensible later stage. That is a proposed progression, not authorization to start it.

## 19. Early-supply context: motivation and terminology

The user uses “bundle” informally for early buyers acquiring a large chunk of supply with low initial capital at risk. This is not synonymous with a Jito transaction bundle. A coin can have concentrated launch ownership, later accumulation, direct supply redistribution, or some mixture.

Prefer precise feature names:

- **Initial cohort supply share:** acquisition during the first 15 successful buy transactions from launch.
- **Current cohort holdings share:** current balances in initial buyers plus their direct recipient wallets.

This is observed cohort concentration, not proven common ownership or proven developer control. Early timing, common transfers, and coordinated-looking behavior are evidence with limitations, not identity proof. Recipients may be genuine third parties.

The user emphasized that later buyers can corner another position while the coin remains small. Keep that concept separate; later-accumulation cohort detection is not part of the initial first-15 feature implementation.

## 20. Exact cohort boundary and one-hop rule

The user chose **the first 15 successful buy transactions in the coin's initial launch history**, not the first 15 post-graduation trades and not the first 15 distinct wallets. Repeat buyers consume transaction positions but each wallet's current balance is counted only once.

Identify their acquired tokens for initial supply share. At the event-decoding level, specify how multiple buy instructions, multiple buyers in one transaction, and mixed buy/sell transactions are handled without silently changing “15 transactions” into “15 swaps.” These are still implementation details to resolve.

For each original buyer, scan backward from the lookup/snapshot period to its initial qualifying purchase, examining direct outgoing transfers **of this mint**. Earlier wallet activity is unnecessary for the agreed scope. Transfers later within the initial purchase transaction may matter and should not be missed by a transaction-level cutoff.

Add direct recipient wallets. Do not recursively scan their onward recipients. Continue adding new direct recipients of original buyers after initial discovery. A second-hop transfer moves beyond coverage; it is not automatically a sale.

Deduplication means A and B both transferring to C does not cause C's balance to be counted twice. A transferring to B also does not add B again if B is already an original buyer.

Pre-graduation buys and sells need not all be replayed if a reliable balance snapshot is available. The revised plan supersedes the earlier proposal for full pre-graduation flow reconstruction.

The user rejected allocating every recipient balance back to particular original tokens. For **current cohort holdings**, count the wallet's full current balance of this mint, including later independent purchases of that same coin. Other tokens are irrelevant. Consequently current holdings can increase and may exceed the initial acquired share; it is not a strict remaining-original-inventory statistic.

Token accounts should be resolved to relevant wallet owners and aggregated correctly. Pool/program accounts should not accidentally be treated as ordinary recipient holders. The precise eligibility rules require an implementation audit.

## 21. Graduation-time enrichment workflow

Discovery happens at graduation. Launch history is retrieved retrospectively to enrich post-graduation context.

1. **Detect graduation and begin observation immediately.** Record post-graduation swaps while cohort fields are pending.
2. **Launch asynchronous historical lookup.** Locate creation and the first 15 successful buy transactions; identify unique buyers and initial acquired supply.
3. **Discover one-hop recipients.** Inspect original buyers' relevant token-transfer activity back to their initial buys. Do not expand recursively.
4. **Fetch balances for the unique tracking set.** A current snapshot replaces replaying every earlier buy/sell for the current-holdings measurement.
5. **Reconcile with concurrent live activity.** Attach source slot/time, avoid double-counting events covered by the snapshot, and process later updates.
6. **Publish readiness and measurements.** Pending/unknown is not zero. Preserve coverage limitations and actual availability time.
7. **Maintain balances and recipients.** Update on relevant swaps and transfers, not merely price observations from one pool.

The user expects a few seconds at most. Treat that as a latency target to measure, not a guaranteed provider capability. Historical transaction retrieval may paginate; freshness and coverage should not be guessed.

A snapshot fetched after graduation is a lookup-time snapshot unless historical state at the graduation slot is genuinely supported. Queries for many wallets may also return different slots. Define a consistent snapshot/reconciliation policy rather than calling an arbitrary mixture an exact graduation state.

## 22. Historical availability and bundle leakage

Two different times matter: when an underlying chain event occurred and when our live system could actually know the derived cohort feature.

If enrichment takes several seconds, forecasts made before completion must not receive completed cohort fields in the historical replay. Conversely, using pre-graduation history is not inherently leakage if it was retrievable by the decision time; the actual retrieval delay matters.

Never compute a past cohort balance using today's wallet balance. Historical training requires appropriate historical state or reconstruction. The live shortcut of querying current balances does not automatically solve historical feature generation.

Do not retroactively include recipient wallets that only received their first transfer after the evaluated forecast. Cohort expansion must be point-in-time correct.

Emerald's primary-pool swap scope is insufficient evidence of arbitrary pre-graduation wallet-transfer coverage. A small feasibility audit should determine what is already available, what needs enrichment, and whether the latency and historical-state requirements are achievable. This remains a proposed step, not completed work.

## 23. Platform research: how supply is spread across wallets

The conversation researched public documentation and announcements. Capabilities below were documented or reported, not independently exercised. No keys, wallets, transactions, or deployments were used. Sources were reviewed during the discussion; this compilation does not freshly re-test the products.

| Platform | Evidence gathered | Qualification |
|---|---|---|
| J7 / J7Tracker | Official API distinguishes launch same-block multi-wallet buys, individual SOL amounts, and follow-up sniper wallets with delays | Documentation establishes supported configuration, not empirical landing guarantees |
| LaunchBlitz | Official generic transaction API has bundled wallet/amount/delay settings and optional post-launch supply transfer | Exact denominator for percentage transfer was not established; do not assume percentage of total minted supply |
| Uxento / uDev | Product announcements describe bundling plus sniping and sending a percentage of supply to one or multiple recipients at deployment | Atomicity and exact ordering were not verified |
| RapidLaunch | Public integration source implements sniper selection, bundle mode, and a Pump.fun supply-transfer field | Third-party integration evidence, not official platform verification |
| Axiom | Official docs establish multi-wallet management and trading | Specific automated token-splitting capability was not verified from official material |

The main distinction: multiple wallets can independently acquire supply through coordinated buys, or acquired tokens can be transferred afterward. Equal final balances do not imply equal buying histories. A decrease in an original wallet does not prove a sale.

Axiom's published bundle-detection heuristic is also different from our first-15 cohort. Its FAQ describes same-block transaction grouping, subsequent behavior filtering, and detection beyond launch time. A displayed bundle percentage should not be silently substituted for Alpha's defined feature. Heuristics can misclassify and need not identify deployer ownership.

## 24. Relevant quant and ML research discussed

These sources motivate distinctions and possible methods, not an established Alpha edge.

### Forecast -> position decision -> execution

QuantConnect documents a modular separation between alpha forecasts, portfolio targets, risk management, and execution. Boyd and coauthors describe optimization balancing forecasts, risk, transaction costs, and holdings costs. A second trained agent is not required to turn forecasts into positions.

### Direct position learning was considered, not chosen

Deep Momentum Networks illustrate neural models producing exposure and optimizing a financial objective. Supervised action labels were also discussed. Neither removes the need to define success, risk preferences, costs, or usable validation. These are alternatives, not Alpha's current output contract.

### Speculative/small-cap comparisons

Xu and Livshits studied predicting coordinated cryptocurrency pump targets using conventional ML. It is relevant to thin, speculative markets but depends on pump events rather than Alpha's desired ordinary opportunities.

Research on Chinese stocks reports useful return prediction with trees and neural networks and an important role for liquidity, including small-stock behavior. Its stock horizons and microstructure are not directly transferable to newly graduated memecoins.

Avramov, Cheng, and Metzker report that ML return-prediction profitability is concentrated in difficult-to-trade stocks and can weaken materially with costs and economic restrictions. The lesson is that predictability is not the same as collectable profit.

### Catching the Rug: interest, then rejection of the target

The 2026 preprint reports a large Pump.fun/Raydium dataset and first-five-minute classification of approximately one-hour rug outcomes. Its labels include severe TVL drawdown or extensive inactivity. The discussion identified broad labels and reporting inconsistencies, including dataset/test-table discrepancies and contradictory majority/minority descriptions. The initial assistant characterization of “strong results” was explicitly softened.

The user objected that many ordinary speculative coins eventually collapse, making the target too broad. A coin that rises substantially before failing and a coin that declines immediately can share the label but offer very different trading opportunities. Alpha therefore does not adopt this paper's rug label or fixed launch-observation eligibility.

“All tokens go to zero” was a conversational generalization, not a statistical assumption in this document. The relevant objective is conditional post-entry opportunity and risk, not indefinite token survival.

## 25. Decisions, replaced proposals, and unresolved details

### Agreed working decisions

- Strategy name Alpha; historical corpus Emerald.
- Spot-only; no shorts, leverage, or RL.
- No dependency on rare runners rescuing ordinary losses.
- Discover at graduation; observe continuously afterward within coverage.
- Swap-level sequential observations, with explicit elapsed time; no mandatory time-bar aggregation.
- SOL-denominated volume and quote-reserve inputs.
- Tracked context and learned context as distinct, actively used inputs/state.
- One shared model, separate per-coin context.
- Five-minute forecast horizon; five non-overlapping return buckets with the agreed boundaries.
- Forecasts are information, not direct actions.
- Holdings-aware decision stage separate from order execution.
- Initial cohort is first 15 successful buy transactions from launch; distinct wallet balances counted once.
- One-hop recipient tracking from original buyers, including later direct recipients.
- Current holdings use full current balances of this mint in that set, without original-token attribution.
- Async enrichment; pending is not zero; point-in-time availability must be respected.

### Candidate choices, not final specifications

- Small GRU first; LSTM and tree/simple baselines for comparison.
- Forecast updates potentially on every swap.
- Softmax/cross-entropy or another appropriate probabilistic implementation.
- Risk-aware optimization and trading-cost/turnover penalties in the decision stage.
- Paper trading after satisfactory offline validation.

### Replaced or not adopted

- Ten-second candle-like observations as a requirement.
- A mandatory comparison of several bar widths.
- Multi-horizon forecasting as the first agreed output.
- Three quantiles as the final output format.
- A separate worst-decline prediction head.
- A single arbitrary return-threshold entry rule as the complete strategy.
- Direct model actions or target positions as the agreed forecast output.
- Full replay of every pre-graduation buy/sell when a valid balance snapshot suffices.
- Recursive recipient tracking or forensic allocation of every token's origin.
- Rug classification, lifecycle mapping, or resumed runner hunting.

### Still to resolve before a reliable implementation

1. Exact reference and endpoint price policy, numeraire, staleness, and dust handling.
2. Reliable clock/event ordering and unsupported-event treatment.
3. Pool reserve availability/meaning and missing-feature representation.
4. Multiple buys/buyers inside a single qualifying transaction.
5. Token-account-to-wallet resolution, recipient eligibility, and supply denominator.
6. Historical cohort enrichment source and live lookup latency/coverage.
7. Consistent balance snapshot slots and streaming reconciliation.
8. Forecast scheduling during active trading and inactivity.
9. GRU architecture, transforms, chunking, state handling, loss, sampling, and calibration.
10. Chronological train/validation/test schedule and overlapping-label treatment.
11. Baselines and criteria for useful probability forecasts.
12. Decision objective, interpretation of coarse tail buckets, sizing, limits, and exits.
13. Backtest fill model, fees, latency, failed exits, and terminal/censored observations.
14. Rules for stale inputs, reconnects, and any later retraining/promotion.

## 26. Operational questions and scope boundaries

The conversation also addressed whether the external disk was mounted/in use, whether live collection continued, and where local live data was stored. These are dynamic operational facts, not design facts. Prior checks must not be treated as current status.

The historical handoff says the live collector was deliberately left running when RL stopped. The local location discussed was `data/rl_coin_agent_v1/live/collector.sqlite`, separate from the external historical archive. An alive collector does not establish clean coverage or training admissibility. No service status, mount safety, current free space, or current data freshness is certified by this document.

Do not advise unplugging a drive without checking current writers/mount use. Do not print entire stored run configurations when inspecting operational data; configuration fields may contain credentials.

The repository was dirty when this document was written. Existing changes and untracked experiments were left intact. Old documents are historical context, not instructions to resume their workflows. The user considered stale material confusing, but this is not authorization to delete it.

## 27. Proposed next bounded work

The immediate deliverable is this specification. A sensible next task, if separately authorized, is a small data feasibility audit rather than a full training run:

1. Check a bounded sample of coins for chronological swap reconstruction and the proposed feature fields.
2. Test whether first-15 launch history, one-hop transfers, and point-in-time cohort balances are accessible.
3. Measure enrichment latency and identify historical/live differences.
4. Define a valid five-minute label and quantify missing/censored outcomes.
5. Produce a compact EDA summary and baseline forecast plan before committing to large-scale model work.

The purpose is to discover whether the agreed representation can be generated faithfully. It is not to invent an elaborate pool simulator, new lifecycle taxonomy, or a large feature library.

## 28. Source register

### Repository evidence read for this compilation

- [Continuous corpus README](../acquisition_sprint_20260907/continuous_first12h/README.md)
- [September 9 acquisition and historical research handoff](CONSOLIDATED_RL_HANDOFF_2026-09-09.md)

### Research sources reviewed during the conversation

- [Boyd et al., Multi-Period Trading via Convex Optimization](https://stanford.edu/~boyd/papers/cvx_portfolio.html)
- [QuantConnect alpha concepts](https://www.quantconnect.com/docs/v2/writing-algorithms/algorithm-framework/alpha/key-concepts)
- [QuantConnect portfolio construction concepts](https://www.quantconnect.com/docs/v2/writing-algorithms/algorithm-framework/portfolio-construction/key-concepts)
- [Deep Momentum Networks](https://arxiv.org/abs/1904.04912)
- [Empirical comparison of GRUs and LSTMs](https://arxiv.org/abs/1412.3555)
- [Phased LSTM and asynchronous/event-based sequences](https://arxiv.org/abs/1610.09513) — background, not a selected Alpha architecture.
- [DeepLOB](https://arxiv.org/abs/1808.03668) — sequence-model precedent, not evidence that an order-book architecture transfers directly.
- [Xu and Livshits, cryptocurrency pump-and-dump study](https://arxiv.org/abs/1811.10109)
- [Machine Learning in the Chinese Stock Market](https://www.sciencedirect.com/science/article/pii/S0304405X21003743)
- [Machine Learning vs. Economic Restrictions](https://si-cheng.net/wp-content/uploads/2023/05/2023-ms-avramov_cheng_metzker-machine-learning-vs.-economic-restrictions.pdf)
- [Catching the Rug](https://arxiv.org/html/2608.20271v1) — discussed critically; rug target not adopted.
- [scikit-learn preprocessing/leakage guidance](https://github.com/scikit-learn/scikit-learn/blob/main/doc/common_pitfalls.rst)

### Supply-distribution sources reviewed during the conversation

- [J7 launch bundle and sniper wallets](https://docs.j7tracker.io/docs/create-token/bundle)
- [J7 ordered multi-wallet trading bundles](https://docs.j7tracker.io/docs/trade-token/bundle)
- [LaunchBlitz generic transaction objects](https://docs.launchblitz.ai/api/generic-transactions)
- [LaunchBlitz Pump.fun interface](https://docs.launchblitz.ai/api/pump-fun)
- [LaunchBlitz wallet management](https://docs.launchblitz.ai/features/wallets)
- [Uxento product site](https://www.uxento.io/)
- [Uxento announcements](https://t.me/s/uxento)
- [Uxento supply-transfer announcement](https://x.com/uxento/status/2028971913993748969) — announcement text was accessible through its Telegram channel.
- [RapidLaunch public integration](https://github.com/slightlyuseless/rapidlaunch-solana-ai-autolauncher/blob/main/README.md) — integration-author evidence, not official platform confirmation.
- [Axiom multi-wallet documentation](https://docs.axiom.trade/multi-wallet)
- [Axiom bundle-detection FAQ](https://docs.axiom.trade/faqs)

## 29. Short handoff for future work

Alpha is a proposed non-RL, spot-long forecasting-and-decision research direction on Emerald. Discover coins at graduation. Feed ordered individual swaps and explicitly tracked context into a candidate small GRU with separate state per coin and shared weights. Forecast five-minute returns as probabilities for `<−20%`, `[−20%,−5%)`, `[−5%,+5%)`, `[+5%,+20%)`, and `>=+20%`. Do not confuse those probabilities with actions or complete path-risk estimates.

Tracked context includes age, cumulative SOL flow, return since graduation's initial valid observation, drawdown, and asynchronously enriched early-cohort information. The cohort is the first 15 successful launch buy transactions; include original buyers and direct recipients only, counting each wallet once. Current holdings mean full current balances of this mint within that set, not forensic original-token inventory. Respect when enrichment actually becomes available and do not assume Emerald already includes the required launch/transfer history.

The decision layer should ask whether changing current holdings is better than doing nothing under explicit costs and risk preferences. Its objective and implementation remain unresolved. Evaluate forecasts independently from trading results, use chronological unseen data, preserve quiet periods and real crashes, and test whether apparent profits survive removal of exceptional winners. Preserve raw archives and old work. Do not restart legacy experiments or implement unapproved work.

---

## 30. September 18 addendum: current authority and implementation status

**Read this addendum before using the earlier handoff.** Sections 1–29 preserve the original September 16 discussion. Later decisions and measured results below supersede conflicting earlier proposals. In particular, Alpha now has an implemented nine-feature GRU and explicitly authorized training diagnostics. Ownership features are omitted, the implemented amount channels use USD, and some previously unresolved price/training conventions have provisional implementations. None of this establishes a profitable strategy.

The user chose isolation in `alpha/` instead of deleting coupled historical code and data. Preserve Emerald and existing services. Legacy decoder imports and the `.venv-rl` environment name do not mean RL has resumed. The user has authorized this update to the original exhaustive document outside `alpha/`; that is not general permission for unrelated root-level changes.

Completed work includes feature-distribution investigations, opening-buy threshold inspection, nine-feature model scaffolding, one whole-coin training pass, twenty additional passes on that same coin, and fresh-weight short-section memorization diagnostics. No multi-coin trainer, held-out evaluation, trading backtest, live training, or live trading has been completed. No further experiment is authorized merely by this handoff.

## 31. What the feature investigations clarified

### Extreme values and observation weighting

Return since start is a per-observation measurement: current valid execution price divided by the first valid observed execution price, minus one. It changes as swaps arrive. Assigning it to every swap does not combine coins' prices. However, pooling those rows for a percentile gives busy coins more influence.

The saved August 4 coins-11–40 report covers 188,236 SOL-pool swaps from 29 decoded SOL coins among 30 selected coins. Its swap-weighted median return-since-start is 1288.58 as a fraction, approximately +128,858%; that is not a claim that the typical coin or attainable trade returned that much. The report also includes very large individual quote amounts. The first-ten report covers another 24,252 swaps. These bounded reports are not a final population-wide scaling specification, nor proof that an intended two-day EDA was fully completed.

The earlier conversation contrasted very different swap-weighted and coin-weighted summaries. The useful lesson is the weighting distinction, not treating an extreme pooled number as ordinary performance. A coin with 100,000 observations contributes 200 times as many row-level errors as one with 500 if all rows receive equal weight. The user chose **equal total weight per coin**: average valid errors within each coin, then average those coin averages. This does not mean every coin offers equal executable opportunities, and spoofed volume is not a count of independent opportunities. A multi-coin implementation has not yet tested this policy.

Scaling compresses numerical magnitude; it does not repair an incorrect decoder, turn an untradeable price into an executable one, or prove an extreme observation is genuine. Conversely, a large return does not itself establish a bad starting price. Newly graduated coins' broadly similar opening economics make casual explanations based on arbitrarily cheap initial prices inadequate without examining actual records.

See [first-ten report](../alpha/generated/first10/report.md), [coins-11–40 report](../alpha/generated/coins_11_40/report.md), and their adjacent machine-readable summaries. Preserve genuine crashes and unusual activity rather than silently clipping or dropping them.

### Opening-buy eligibility rule

The motivation evolved from concern about manipulated-looking charts to a modeling question: avoid teaching the model to rely on abnormal openings whose apparent opportunities may not be usable. The user inspected examples, including lower bands and additional dates, and provisionally selected 100 SOL. This is not a validated manipulation detector or proof of non-tradeability.

Current rule: identify the **first successfully decoded swap transaction in the observed post-graduation primary pool**, resolve its order, and reject the entire coin if any individual buy inside that transaction has actual fee-exclusive quote amount **>=100 SOL**. Do not sum smaller buys; do not apply this opening rule to arbitrary later buys. A sell-only first swap transaction passes this particular gate. All internal swaps belong to the containing transaction; no simulated entry between its internal events is allowed.

Implementation uses actual buy quote transferred including LP fee minus LP fee, not a requested spending budget. Historical threshold scripts used `quote_amount_in` and initially strict `>` comparisons; current training uses realized fee-exclusive amounts and inclusive `>=`. Those distinctions matter near the boundary. Do not silently claim the older threshold counts exactly validate the current gate without recomputation. The historical reports remain exploration evidence, not ground-truth scam labels.

## 32. Current nine-feature contract and contexts

Exactly nine prepared numbers enter the neural network, in this order:

| Input | Definition | Implemented transform |
|---|---|---|
| `buy_direction` | Buy relative to this token = 1, sell = 0 | Unchanged |
| `swap_usd` | Actual fee-exclusive quote amount exchanged, converted at fixed daily SOL/USD | `log1p` |
| `price_change` | Execution price / previous valid observed execution price − 1 | `log1p`, equivalent to log price ratio |
| `elapsed_seconds` | Seconds since previous observed swap | `log1p` |
| `quote_reserve_usd` | Reconciled physical quote-side pool reserve after the event, converted to USD | `log1p` |
| `age_seconds` | Elapsed seconds since graduation | Divide by 43,200 |
| `cumulative_usd` | Cumulative absolute quote volume of buys AND sells observed so far | `log1p` |
| `return_since_start` | Current execution price / first valid observed execution price − 1 | `log1p` |
| `drawdown` | Current execution price / highest valid execution price observed so far − 1 | Unchanged fraction in [−1, 0] |

The later implemented USD convention supersedes the original SOL-input proposal. Internally, price ratios can use SOL/token because the conversion rate is fixed. The trial uses 73.63 USD/SOL, from the Coinbase one-minute candle closing at August 4 midnight America/Toronto, available at epoch 1785816000. The local reference and source hash are recorded in [the FX file](../alpha/gru/sol_usd_2026-08-04_trial.json). This is a historical modeling convention, not a live price claim. No fitted standardization has been used in the actual trials; the optional scaler remains identity after fixed transforms.

**Tracked context** consists of explicit causal counters and references: age, cumulative volume, first/previous/high prices, last timestamp, and ordering state. **Learned context** is the GRU hidden state computed from successive nine-feature observations. **Weights** hold shared learned parameters across training examples. Starting a new coin resets tracked/learned context, not shared weights. Concurrent live coins would require separate per-coin states. A new walkthrough also resets its state and reconstructs it from the start.

At the first valid swap, previous-price change, time gap, return since start, and drawdown initialize to zero. A genuine zero is not missing data. Missing reserve or undefined required price is an upstream error, not a model input of zero. The model does not own filtering, transformations, imputation or data repair. No missingness channels, zero-filling, forward-filling or arbitrary dropped-observation policy were added.

### Ownership features deliberately deferred

Initial early-cohort supply and cohort holdings remaining are both omitted. The agreed exploratory cohort definition remains first 15 launch buy transactions plus direct one-hop transfer recipients, not proof of deployer control. But lookup-time balances cannot be retroactively treated as graduation-time balances. Historical reconstruction was judged too involved for this baseline, and initial supply alone could encourage misleading assumptions about remaining holdings.

Future live-collected training data could support a new model version with ownership inputs if those measurements are recorded causally. That is different from suddenly adding extra inference inputs or giving unavailable features more weight. Changing nine inputs to eleven changes the input contract and requires an explicit compatible training/migration plan; the current checkpoint is not an eleven-feature model.

## 33. Implemented model, targets and data preparation

The current network is a unidirectional, one-layer GRU with 32 hidden values and a linear five-output head: 4,293 parameters. Softmax converts its logits into probabilities for the existing five non-overlapping five-minute endpoint-return buckets. These are neither recommended actions nor position sizes. The execution/holdings-aware decision layer remains unimplemented.

For a forecast at time t, the target endpoint is the latest valid transaction-end execution price **at or before t+300 seconds**, no more than 60 seconds stale, within verified collection coverage. No later trade is borrowed to fill the deadline. Price is fee-exclusive quote exchanged divided by tokens exchanged. It is an observed execution mark, not a guarantee that our hypothetical order could fill there. Labels near coverage end or with stale endpoints are unscored; their input swaps still update context.

Forecast horizon, observation frequency, trading frequency and training-update frequency remain separate concepts. A 12:04 observation predicts approximately 12:09, not a common 12:05 endpoint shared with earlier observations. Historical offline fitting can have those future labels already available to its loss while excluding them from inputs. It is not a faithful simulation of causal live weight updates; a live trainer must wait for outcomes to mature.

The archive adapter orders by slot, transaction index and event order; deduplicates transaction signatures within its bounded slot buffer; checks page chains, checksums, counts, coverage and decoding consistency; and fails on unsupported required data. Every internal swap updates context, but only the last swap of a completed transaction contributes an externally actionable/scored forecast. No new raw-transaction database was created.

Code lives under [alpha/gru](../alpha/gru/README.md): `contract.py`, `features.py`, `model.py`, `runtime.py`, `archive.py`, `trial.py`, and explicit CLI runners. Runtime sessions are inference adapters, not live-trading deployment. Schema `alpha-gru-v2-nine-features` checks feature order, horizon and bucket boundaries when loading checkpoints; incompatible old input-channel checkpoints are rejected.

## 34. Whole-coin training arrangement and its limitations

The actual trial settings were seed 7, Adam learning rate 0.001, gradient clipping norm 1.0, CPU with one PyTorch thread, 60-second chunks anchored to graduation, and a 2,048-swap cap that never splits an individual transaction. The cap is a safety bound, not a forecast horizon. Each chunk's summed eligible losses is divided by the coin's total valid-label count. The intended equal-coin weighting is not equivalent to equal chunk weighting or to one giant gradient step when weights and Adam state change between chunks.

The GRU carries hidden state across chunks, but detaches the gradient graph after each chunk. This is truncated backpropagation through time. The computational motivation is bounded memory/work rather than retaining a 12-hour gradient graph. **The 60-second boundary was a provisional engineering choice, not a demonstrated optimum for this domain.**

Forward memory can contain earlier information, but a much later error cannot directly propagate through a detached boundary to teach an earlier event how it should have been stored. Tracked age, return, drawdown and cumulative volume supply useful historical facts directly; they do not replace every sequence-dependent relationship. A five-minute forecast does not mechanically require five-minute backpropagation. Sequence length in swaps also matters: the same minute can contain very different amounts of activity.

The user correctly emphasized that late and early parts have different supplied context. They need not be contradictory lessons. Shared-weight interference or overwriting is a possible mechanism, **not a measured diagnosis of these trials**. Whole-coin training carries a hidden state produced under preceding weight versions; frozen replay reconstructs state under one fixed version. Whether this mismatch materially matters has not been isolated.

Learning rate controls update magnitude, not how much historical context is available. More iterations may help, but neither 20 nor 50 passes guarantees memorization. A sufficiently capable, effectively optimized GRU can often overfit a fixed sequence; that expectation has qualifications about distinguishable inputs, capacity, noise and optimization. Failure to fit one sequence well does not prove no shared patterns exist across many coins, but adding more coins is not a substitute for checking training mechanics.

## 35. First full-coin trial: source, operational fixes and results

The original request was earliest coin from August 4, passing the opening filter. After a slow archive lookup, the user explicitly allowed **any coin from that first date**. The selected coin, used for every subsequent diagnostic in this addendum, is:

`2xaWURVLLg5MHRnXXTr3Tq7PMYukMx2RDZRDGSvkpump`

Its graduation epoch is 1785897400; verified requested coverage ends at 1785940600, twelve hours later. Selection was storage-convenient, not based on returns: first eligible self-contained SOL coin in the smallest August 4 shard. Its opening swap transaction passed the >=100-SOL filter; the historical audit also records that opening as containing no buys.

### Archive delay and loader correction

The old lookup helper sought between small headers throughout a compressed archive. The previous threshold scan used that same helper but indexed a day once for many coins; the original trial would repeat lookup per candidate. The slow first scan was observed waiting on disk reads. Cold caches or drive performance were not proven causes, and the fact that older scans used the same helper means the exact timing difference was not fully diagnosed.

The replacement selects a 504 MB shard and reads it sequentially once, retaining only page locations in RAM. Selected pages still undergo checksum and chain checks. This completed far faster in the observed run, without changing raw archives. Older summaries did not contain reusable saved page offsets; no persistent index was invented after the fact.

Run v1 was cancelled before training. Run v2 stopped because the new loader incorrectly accepted only `helius-full-page-v1`; the actual archive writer also supports `helius-swap-decoder-page-v1`. The adapter was corrected and regression-tested without disabling validation. Run v3 was the first actual training run. These were implementation issues, not evidence the selected coin should be silently dropped.

### Measured one-pass outcome

31,674 swaps/transactions were processed. There were 31,505 valid five-minute labels, 146 stale endpoints and 23 endpoints outside coverage. No excluded target removed its observation from context. The class counts for buckets 0–4 were 7,779; 5,334; 4,287; 4,402; and 9,703.

| Metric | Initial random weights | Frozen replay after one pass |
|---|---:|---:|
| Top-bucket accuracy | 13.61% | 16.28% |
| Cross-entropy, lower is better | 1.639309 | 1.657964 |
| Brier error, lower is better | 0.813674 | 0.819722 |

657 optimizer updates occurred, weights changed and remained finite, and the checkpoint successfully reloaded. Nevertheless, probability quality worsened slightly. The phrase “did not improve” referred to probability scores, not a claim every metric or every forecast worsened. This established a functioning bounded run, not useful predictive performance. See [the full first-trial result](alpha/gru/ONE_COIN_RESULT_2026-09-18.md).

## 36. Twenty additional sequential passes

The user then explicitly requested twenty passes one after another. These continued from the saved one-pass weights: **21 whole-coin passes total**, not twenty independent models. The earlier checkpoint did not save Adam state, so Adam was initialized once at the start of the continuation and retained across all twenty new passes. Model weights were not reset. Every full walkthrough reset and reconstructed coin context.

The same source/feature/label contract was verified. Prepared numeric tensors were cached only in RAM (1,393,656 bytes) to avoid reading the drive forty more times. No raw-data copy or transaction database was created. Each pass was followed by frozen same-coin replay. All twenty checkpoints and confusion matrices were saved separately; the original checkpoint was untouched. There were 13,140 additional updates; train/evaluation loops totaled about 93.1 seconds excluding preparation.

| Additional pass | Top-bucket accuracy | Cross-entropy |
|---:|---:|---:|
| Start | 16.28% | 1.657964 |
| 1 | 16.07% | 1.635059 |
| 2 | 14.54% | 1.765414 |
| 3 | 17.18% | 1.782779 |
| 4 | 18.06% | 1.743725 |
| 5 | 18.34% | 1.709853 |
| 6 | 19.73% | 1.723550 |
| 7 | 20.49% | 1.698307 |
| 8 | 21.13% | 1.684024 |
| 9 | 21.61% | 1.664495 |
| 10 | 23.87% | 1.668819 |
| 11 | 23.49% | 1.631876 |
| 12 | 24.49% | 1.622433 |
| 13 | 22.89% | 1.591806 |
| 14 | 23.70% | 1.549561 |
| 15 | 23.96% | 1.529083 |
| 16 | 23.86% | 1.529192 |
| 17 | 24.64% | 1.520172 |
| 18 | 28.52% | 1.496027 |
| 19 | 24.90% | 1.480878 |
| 20 | 24.90% | 1.477254 |

Best accuracy was pass 18; best probability loss was pass 20. Final Brier error was 0.743869. Accuracy counts whether the most likely bucket was correct; cross-entropy evaluates the probability assigned to the actual bucket. Better probabilities can coexist with lower top-choice accuracy.

As descriptive same-coin baselines, always choosing its most frequent bucket yields 30.80% accuracy, while always outputting its empirical full bucket distribution yields cross-entropy 1.555168. Final model accuracy was below the majority baseline, but probability loss beat the constant-distribution baseline. Those baselines use the whole coin's labels and are not causal live signals. The correct conclusion is **measurable in-sample improvement, still weak full-coin classification, no demonstrated transferability**—not “nothing learned” and not “good forecasting.”

Sequential passes cannot be parallelized as independent copies while preserving this accumulation: later passes require earlier weights. Separate settings/seed experiments could run in parallel, but would be different models. See [all continuation results](alpha/gru/REPEAT20_RESULT_2026-09-18.md).

## 37. Intentional short-section overfitting: rationale and execution

The user wanted intentional memorization to test basic learning before assuming the full-coin result merely needed more iterations. The assistant proposed a short contiguous-section diagnostic and waited for approval. After approval, separate fresh random weights were used; no existing model was cleared or overwritten. The goal was a fit check, not generalization or profitability.

Predeclared bounds: up to 2,000 passes or 180 training seconds; stop successfully after ten consecutive frozen evaluations with accuracy >=99% and cross-entropy <=0.05. Same nine transforms, 32-hidden-value GRU, seed 7, learning rate 0.001 and gradient clip 1.0. One update over the full selected section per pass, using mean eligible-label loss.

### First attempt: constant-label section, insufficient diagnostic

The first minute from graduation, capped at 512 swaps at complete transaction boundaries, covered 39 seconds. All 512 targets were bucket 4. It reached 100% accuracy and 0.031981 loss at pass 61. That only demonstrated learning a constant class, so it was explicitly rejected as adequate evidence of discriminating different outcomes. Its artifacts remain preserved.

### Mixed-outcome contiguous section

The useful diagnostic used 128 consecutive transactions: 64 preceding and 64 starting at the first valid target-bucket change. This was **outcome-aware sample selection for memorization**, not an unbiased validation set. The window spans seconds 41–49 after graduation, timestamps 1785897441–1785897449. It contains 119 bucket-4 targets and nine bucket-3 targets.

All 530 preceding swaps are replayed under the current weights before every training pass and frozen evaluation. That supplies proper tracked and learned context without pretending the section starts a new coin. Warmup is without gradients; its hidden state is detached, then the entire selected section is differentiated without an internal boundary. No later transactions enter the inputs. Future prices appear only in the ordinary five-minute targets.

| Pass | Frozen accuracy | Cross-entropy |
|---:|---:|---:|
| Fresh weights | 0.00% | 1.486355 |
| 100 | 92.97% | 0.255270 |
| 200 | 92.97% | 0.140978 |
| 300 | 98.44% | 0.079653 |
| 400 | 98.44% | 0.065489 |
| 483 | 99.22% | 0.048552 |

Final result: **127/128 correct**, including all 119 bucket-4 cases and eight of nine bucket-3 cases. Constant majority guessing would score 92.97%, so the result is not only learning the dominant class. Brier error reached 0.018115. The near-perfect criterion held for ten consecutive evaluations; training/evaluation took about 11.7 seconds excluding preparation. Fresh and previous checkpoints remained separate.

Twenty-one tests passed, including a synthetic check that selection is contiguous, warmup contains exactly the preceding observations, and warmup-plus-section inference matches uninterrupted inference. The saved model reloaded successfully; the last ten evaluations satisfied the stopping criterion. See [the diagnostic report](alpha/gru/SECTION_OVERFIT_RESULT_2026-09-18.md).

## 38. What we have and have not learned

**Established:** the current GRU, existing input representation, learning rate and optimizer can nearly memorize one small, nonconstant section with proper preceding context. Whole-coin repeated practice also improved probability scores, although its accuracy remained weak. We have concrete repeatable run artifacts rather than just a theoretical proposal.

**Not established:** that 60-second truncation caused the full-coin weakness; that learning rate is optimal or defective; that old contexts are being overwritten; that the model can memorize all twelve hours; that all decoding/labels are globally correct; that the data contains profitable signal; or that these weights generalize to other coins/dates.

The short-section and whole-coin runs differ in section length, repeated exposure, number and arrangement of updates, loss normalization and how preceding state is reconstructed after updates. The short segment is also highly imbalanced and contains only two of five classes. It therefore does not isolate any single cause. The original full-coin chunks already backpropagate within their boundaries; the successful diagnostic is not proof that merely “removing truncation” fixed the problem.

Near-perfect same-section performance demonstrates memorization capability, not predictive power on unseen sequences. Conversely, poor full-sequence memorization does not prove no transferable relationships exist. Future comparisons could isolate update scheduling, backpropagation span, scaling, learning rate or capacity under matched conditions, but **no such follow-up has yet been chosen or authorized**. Likewise, simply running another 50 full passes has not been approved as the automatic next step.

## 39. Current artifact map and operational handoff

| Item | Location |
|---|---|
| Current contract and implementation | [alpha/gru/README.md](../alpha/gru/README.md), [trial mechanics](alpha/gru/TRIAL.md) |
| One-pass results | [ONE_COIN_RESULT_2026-09-18.md](alpha/gru/ONE_COIN_RESULT_2026-09-18.md) |
| Twenty additional passes | [REPEAT20_RESULT_2026-09-18.md](alpha/gru/REPEAT20_RESULT_2026-09-18.md) |
| Fresh-weight overfit diagnostic | [SECTION_OVERFIT_RESULT_2026-09-18.md](alpha/gru/SECTION_OVERFIT_RESULT_2026-09-18.md) |
| Original whole-coin weights/manifest | `alpha/generated/gru_trials/one_coin_20260918_v3/` |
| Twenty separate continuation checkpoints and final Adam state | `alpha/generated/gru_trials/one_coin_20260918_repeat20/` |
| Single-class prefix diagnostic | `alpha/generated/gru_trials/one_coin_20260918_prefix_overfit/` |
| Successful mixed-section checkpoint and every-pass metrics | `alpha/generated/gru_trials/one_coin_20260918_mixed_overfit/` |
| Run settings | [one_coin_trial_2026-09-18.json](../alpha/gru/one_coin_trial_2026-09-18.json) |

Run directories contain manifests, source/configuration evidence, metrics and checkpoints; generated artifacts are excluded from Git. Base checkpoints preserve model/schema/transform state, not automatically Adam state. The repeat20 directory additionally saves final Adam state; do not assume every saved checkpoint can resume an identical optimizer trajectory. The runners use explicit execution flags and refuse to overwrite their run directories.

Operationally, the drive was mounted during these tasks and raw reads completed. That historical fact is not permission to unplug it later or a current check of other processes. No collection service was changed. All diagnostics above are finished; no model is approved for trading or production. Preserve the original full-coin and fresh diagnostic weights separately, and obtain the user's direction before more training.

## 40. September 30 update: current authority and task status

The user approved a bounded parallel hyperparameter search, subsequently stopped
the remaining finalist reruns because performance was disappointing, and then
approved a frozen replay on training coins to diagnose that weakness. All of that
work is finished or explicitly stopped. This update is documentation, not permission
to resume training, change targets, acquire data, evaluate test coins, or deploy.

Run: `alpha/generated/search_20260930_v1`. All 16 initial fits finished; one of
four finalist seed reruns finished before shutdown, and three were interrupted.
At 2026-10-01 03:43 UTC, the supervisor and workers were confirmed absent and
all four finalist epoch checkpoints were verified loadable. No saved results or
checkpoints were deleted. Partially processed epochs were not saved. The stop is
recorded in `status.json` and `stop_record.json`; older per-trial status files and
`health_check.json` retain last-running snapshots. Do not mistake them for live jobs.

The health-check heartbeat was changed from three to ten minutes, then paused on
shutdown. During monitoring, metrics remained finite and completed best-checkpoint
hashes matched. Memory pressure eventually reached macOS warning level 2; automatic
admission dropped to one, without interrupting active fits. There were no queued
confirmation fits then. No training failures were reported.

## 41. Current data, features, targets, and context

The frozen cohort uses 100 training coins from August 4 and 50 validation coins
from August 8, 2026. The search and subsequent diagnostic did not load the 50 test
coins. Older experiments did examine that test split; it is not a pristine holdout.
This is an exploratory single-split search, not cross-validation or a demonstrated
representative sample of all Emerald dates. Coin histories remain sequential and
continuous within coverage, after the existing opening filter; no lifecycle labels.

There are 375,812 active training labels and 62,068 quiet labels; validation has
226,042 active and 30,406 quiet labels. Rolling horizons overlap, so label count
is not independent sample count. See `alpha/generated/cohort_class_profile_20260930/PROFILE.md`.

The current quiet-aware model has **11 inputs**, not the historical nine-input
scaffold and not the original bundle proposal:

| Input | Current preparation |
|---|---|
| Buy direction | Binary |
| Swap amount | USD using a fixed daily quote conversion; log1p |
| Price change | Log ratio to previous valid price |
| Time since previous swap | log1p seconds |
| Quote-side physical pool reserve | USD; log1p |
| Age since graduation | Seconds divided by 43,200 |
| Cumulative volume | USD; log1p |
| Return since start | Log ratio to first valid observed price |
| Drawdown from observed high | Current price / observed high minus one |
| Is trade | Binary, distinguishes quiet updates |
| Price age | log1p seconds since last valid price |

**Tracked context is actively used:** age, cumulative volume, return since start
and drawdown are supplied with every observation. The statement that there are
no explicit trailing summaries does NOT mean these running inputs were omitted.
What is absent is an explicitly calculated recent-window measurement such as
two-minute buy volume, recent buy/sell imbalance, or momentum acceleration. The
GRU must learn those relationships from sequence and tracked context. Its learned
context is the recurrent hidden state, reset between coins; weights persist across
coins. Bundle/holdings inputs remain excluded.

After 60 seconds without swaps, quiet updates occur every 60 seconds until another
swap or coverage end. They carry the recorded price and cumulative state, update
elapsed time and age, and add no volume. Active means a scorable real transaction-end
observation, not a manually assigned high-activity regime. A trade after silence is active.

The target is the last recorded price at or before t+300 seconds divided by the
origin price minus one. Buckets are r < -.20; -.20 <= r < -.05; -.05 <= r < .05;
.05 <= r < .20; r >= .20. The former 60-second target freshness rule is no longer
used in this experiment. Unchanged recorded price yields zero return; this is not
an executable-price guarantee. Targets at or beyond coverage end are ungraded.
Internal transaction swaps supply context, but only transaction-end origins are
scored. Approved zero-output sells remain context with a held price, not scored
trade origins. Endpoint targets do not describe intervening upside/downside.

Optional standardization follows the fixed transforms: training-only weighted mean
and population standard deviation for nine continuous channels, leaving buy direction
and is-trade unchanged. Both scaled and unscaled search variants retain logarithms.

## 42. Exactly how this cohort was trained

Each GRU has one or two recurrent layers, width 32 or 64, no dropout, and a linear
five-class output head. Each fit starts fresh. Coin order is shuffled each epoch;
events inside each coin are never shuffled. Memory starts empty for each coin.

Chunks end at graduation-relative minute boundaries or a maximum of 2,048 rows,
without splitting a transaction. Hidden state carries forward, but is detached
at each chunk boundary: later loss does not backpropagate through earlier chunks.
Thus a five-minute target is NOT five minutes of backward learning. This truncation
limits direct training of long-range memory; its actual effect here has not been isolated.

Gradients accumulate across all chunks of a coin, then Adam takes **one optimizer
step per entire coin** after clipping the accumulated gradient norm to 1. Weights
do not change midway through that coin. One full epoch is 100 updates; a 40-epoch
fit is 4,000 updates. The update schedule was fixed, not tuned.

Training minimizes ordinary cross-entropy, with equal total loss mass per coin
and 80/20 active/quiet mass within coins that have both. A sole available group
gets full mass. Within each group, eligible examples have equal weight, not classes.
Equal coin weighting does not guarantee identical parameter effects after clipping
and Adam. Active training class shares are 52.59%, 11.59%, 14.93%, 7.99%, 12.90%.

Cross-entropy rewards probability assigned to the observed class. It is standard
to train with this loss and select checkpoints by macro-F1; calling this a proven
"mismatch" or bug was too strong. They reward different aspects of predictions,
and imbalance may contribute to poor minority recognition, but this is not a
diagnosis. Earlier moderate class weighting was separately tested and did not
improve the ordinary model overall; see `alpha/gru/CLASS_WEIGHT_RESULT_2026-09-30.md`.

## 43. Search protocol and measured results

Grid: width 32/64, layers 1/2, Adam rate .0003/.001, standardization off/on: 16
configurations, seed 7. Maximum 40 epochs; patience eight; significant improvement
threshold .001. Best numerical active validation macro-F1 is saved even if the
small improvement does not reset patience. Validation never updates weights.

Macro-F1 comes from the sum of per-coin normalized confusion matrices, averaged
over eligible coins, then the unweighted mean of five class F1 scores. It is not
accuracy, raw-swap F1, or the mean of individual-coin F1 scores. Quiet metrics are
separate, not in selection. Ties use active validation CE, then configuration ID.

| Width | Layers | Learning rate | Standardized | Best active validation macro-F1 |
|---:|---:|---:|:---:|---:|
| 32 | 1 | .0003 | No | .301261 |
| 32 | 1 | .0003 | Yes | .294011 |
| 32 | 1 | .001 | No | .363747 |
| 32 | 1 | .001 | Yes | .308725 |
| 32 | 2 | .0003 | No | .334887 |
| 32 | 2 | .0003 | Yes | .296886 |
| 32 | 2 | .001 | No | .355640 |
| 32 | 2 | .001 | Yes | .346107 |
| 64 | 1 | .0003 | No | .332762 |
| 64 | 1 | .0003 | Yes | .303029 |
| 64 | 1 | .001 | No | .364481 |
| 64 | 1 | .001 | Yes | .328901 |
| 64 | 2 | .0003 | No | .355448 |
| 64 | 2 | .0003 | Yes | .319632 |
| 64 | 2 | .001 | No | .349639 |
| 64 | 2 | .001 | Yes | .368398 |

The top two were width64/layers2/scaled and width64/layers1/unscaled, both rate .001.
Four confirmation fits used seeds17/29. Only the one-layer seed17 fit completed:
macro-F1 .337102, best epoch14, stopped after20. The other three were stopped by
the user. There is no completed three-seed ranking, no final robust winner, and
no production promotion. Initial winner means seed7 grid winner only.

Earlier validation macro-F1 was .3148 without standardization and .2972 with it.
Those earlier checkpoints were selected by probability loss rather than macro-F1,
so gains in this search cannot be attributed solely to architecture. See
`alpha/gru/SCALING_RESULT_2026-09-30.md` for distinct historical evaluation scores.

The initial winner's active validation CE is 1.15705 and Brier .55827, versus
1.35161 and .67351 for this run's train-fitted active/quiet frequency baseline.
It therefore contains some predictive information on this reused validation set;
poor F1 does not mean literally nothing learned. Upside ROC AUC is .6483 and
average precision .2649, versus an observed equal-coin upside share .1391. These
are selection-exposed diagnostics, not evidence of executable trading profit.

## 44. Frozen training replay: the important diagnostic

The user approved scoring the initial winner on its 100 training coins, without
updating weights. Runner: `alpha/gru/train_replay_diagnostic.py`. Output:
`alpha/generated/train_replay_20260930_v1/results.json`. It loaded best epoch37
from `search_20260930_v1/trials/h64_l2_lr0.001_std1_s7/best.pt`, verified checkpoint
and input-cache hashes, applied the matching precomputed scaling, reset memory
between coins, and used the same evaluation routine. It also replayed the 50
validation coins and reproduced saved validation metrics exactly. Parameters
remained unchanged; no test coins were loaded. Total runtime was about26 seconds,
faster than the initial 2–5 minute estimate.

| Active metric | Training | Validation |
|---|---:|---:|
| Macro-F1 | .366320 | .368398 |
| Accuracy | .622599 | .610647 |
| Cross-entropy | 1.029413 | 1.157048 |
| Brier | .508530 | .558275 |
| Below -20% F1 | .770588 | .758772 |
| -20% to -5% F1 | .172757 | .189034 |
| -5% to +5% F1 | .595782 | .609482 |
| +5% to +20% F1 | .032169 | .042199 |
| At least +20% F1 | .260304 | .242503 |
| Moderate-gain recall | .017625 | .023817 |
| Large-gain recall | .184201 | .168295 |

It predicts crash about76.83% of active training examples and74.41% of validation,
versus actual shares52.59% and51.38%. All figures above use equal coin weighting.
This model struggles on both populations, especially moderate gains. It is not
the simple pattern of excellent training classification followed by failed
validation classification. However, training CE/Brier are better than validation:
similar macro-F1 does NOT prove absence of overfitting in every respect.

The search omitted comparable frozen training metrics while tuning; this was a
diagnostic omission acknowledged to the user. This replay covers ONE checkpoint,
not training learning curves or every architecture. It does not determine a
performance ceiling, prove no useful inputs exist, or establish why learning is weak.

## 45. Next questions and authorization boundary

The immediate task is understanding weak training and validation class separation,
not automatically adding coins or restarting a larger search. The user requested
a component-by-component explanation, now captured above, and this documentation
update. No next intervention has been selected or authorized.

Potential investigations, NOT scheduled work: isolate backward-learning span,
whole-coin update frequency, optimization duration/capacity, loss weighting,
feature information and target definition. These were mostly held fixed by the
grid. Short backward chunks and one update per coin are consequential assumptions,
not established bugs. More data may help generalization but is not proven to fix
the observed weak in-sample separation. A .8 macro-F1 is not promised or known
attainable. Endpoint forecasting may miss transient opportunities; alternative
barrier/path targets remain unapproved, not a reason to silently change labels.

Keep tracked context clearly distinguished from learned memory and explicit
trailing-window features. Preserve existing raw data, checkpoints, and frozen code.
Ask for direction before implementing or running another experiment.


## 46. October 1, 2026: GRU findings and decision to revisit LightGBM

**Current direction supersedes section 45:** set aside further GRU experimentation
and revisit a simpler five-minute LightGBM forecasting model. The user requested
this pivot be recorded and a dated working document created. This is a research
direction, not a claim that LightGBM is optimal or that the GRU cannot work.
Implementation and training have not started for the revisit.

What we learned:

- The initial search winner has weak class separation on training as well as
  validation (active macro-F1 .3663 / .3684), especially moderate gains. It does
  learn some probability signal; low F1 does not mean no learning.
- The 99.22% memorization result concerned only 128 transactions spanning a small
  two-class section, after 483 passes. It did not demonstrate whole-coin fitting.
  The older full-coin repeat experiment ended at 24.90% accuracy versus a 30.80%
  majority-class baseline, although probability loss improved.
- October 1 local checks found no substantive label disagreement in the cached
  150-coin audit; one floating-point boundary discrepancy was resolved against
  raw data. Independent feature/label calculations matched seven checked raw
  histories. This limited audit does not certify every decoder or data assumption.
- Controlled fits on 100 train / 50 validation coins did not fix weak fitting:

| Experiment | Active training macro-F1 | Active validation macro-F1 |
|---|---:|---:|
| Saved GRU32 comparison checkpoint | .3393 | .3637 |
| Longer backward chunks | .3390 | .3586 |
| Width 128 instead of 32 | .3117 | .3291 |
| Three added recent-activity features | .3124 | .3256 |

These compare against the GRU32 control, not the larger initial search winner.
All three treatment fits completed; the run was interrupted at the user's request
because it took too long. Top-level stop records are historical interruption
metadata; treatment result files contain the completed scores. No test coins were
used in this triage. Additional practice/update frequency was deliberately excluded.
Scaling and moderate class weighting also failed to provide a consistent fix in
separate earlier experiments.

The endpoint target misses temporary upside: roughly 33% of active training
origins hit a recorded +20% transaction-end mark within five minutes but finished
below +20%. This is a target-versus-path limitation, not proof of executable
opportunities or the cause of weak fitting. No alternative target was adopted.

Potential bottlenecks remain unresolved: one optimizer update per coin, truncated
backward learning despite continuing forward memory, loss priorities, and the
burden of learning useful summaries from swap inputs. More data, more iterations,
an LSTM, or more hyperparameter tuning has not been established as the solution.
Failure on full histories already appeared with one coin; multi-coin interference
is a hypothesis, not an observed causal diagnosis.

The historical LightGBM benchmark used 5,025,505 training rows from August 4–13,
validation August 14–16, and development test August 17–18. Fixed configurations
with validation-fitted probability calibration beat the constant probability
baseline by about 20% at 1, 2, and 5 minutes. Three completed walk-forward folds
also showed improvement. It had 105 mostly engineered history/context features;
its scores cannot be directly compared with Alpha's different cohort, buckets,
and weighting. There was no hyperparameter search establishing optimal settings.
Each horizon had independent models, so retaining only five minutes reduces scope
and compute rather than removing competing learning objectives from a shared model.

Artifact volume has become a navigation problem. Old reports, interrupted status
files, different selection rules, and different populations must not be blended
into a single result. Preserve the artifacts and use a short curated index rather
than creating another exhaustive handoff or resuming stale jobs.

Working entry point: [Revisiting LightGBM — October 1, 2026](alpha/REVISITING_LIGHTGBM_2026-10-01.md).


## 47. October 1: authorized fixed LightGBM baseline completed

The user approved retaining the GRU inputs (including age since graduation),
adding 10 causal rolling summaries, and fitting/validating on the same 100/50
coins without hyperparameter tuning. One fixed 300-tree fit completed in 28 seconds.
No test coins were evaluated; no search, calibration or validation early stopping
was performed. Active equal-coin train/validation accuracy is .7547/.6151,
macro-F1 .6342/.3573, and CE .6925/1.1448. Validation CE beats the train-fitted
frequency baseline 1.3516 by 15.30%. Gain-bucket recall remains weak out of sample:
moderate .75%, large 11.63%, despite train recall 30.29%/51.58%.

The tree fits training much better but shows a substantial train/validation gap.
It does not consistently outperform the saved GRU on validation, and extra inputs
prevent interpreting this as an isolated architecture test. The reason for limited
transfer remains unresolved. No new fit/search is automatically scheduled.

Full contract, per-bucket scores and verification:
[Fixed LightGBM result](alpha/lightgbm/FIXED_RESULT_2026-10-01.md).
Run artifacts: `alpha/generated/lightgbm_fixed_20261001_v1/`.


## 48. October 1: bounded LightGBM tuning completed

The user authorized hyperparameter tuning of the fixed 21-input LightGBM.
Completed 21 of 24 frozen candidates in 622 seconds; a ten-minute soft budget
stopped additional trials. Same 100/50 cohort, features, labels and weighting;
no calibration, test scoring, feature selection or acquisition. Active equal-coin
validation CE selected both hyperparameters and early stopping round. Selected
trial 16: 221 rounds, learning rate .02, leaves 15, depth 5, minimum leaf rows 1000,
row/feature sampling .9, L1 5 and L2 1.

Active train/validation macro-F1 .442914/.322547; CE .893207/1.114740; accuracy
.662033/.612158. Validation CE improved 2.63% over fixed 1.144813, but macro-F1
fell from .357272 and gain recall worsened: moderate .04%, large 3.91%, versus
fixed .75%/11.63%. No completed candidate exceeded fixed validation macro-F1.
The probability-loss leader is not an automatic replacement for a class-recognition
objective. Both models are preserved. Reused validation scores are selection-exposed,
not fresh test performance. No further fit or search is scheduled.

[Detailed tuning results](alpha/lightgbm/TUNING_RESULT_2026-10-01.md).
Artifacts: `alpha/generated/lightgbm_tuning_20261001_v1/`.


## 49. October 1: follow-up diagnosis separates ranking, decisions and transfer

The user asked to investigate further. Frozen audits plus three fixed diagnostic
fits completed, using only the existing train/validation cohort. The tuned model
retains modest >=20% ranking signal: validation AUC .6546, AP .2605, and 29.61%
observed >=20% outcomes in its highest-scoring decile versus 13.91% overall.
Its 3.91% argmax recall understates that ranking signal; top-decile rates are
retrospective observations, not executable trades or live thresholds.

Train-only class-frequency adjustments to frozen argmax increase F1 to about .39,
but add false positives; these are decision rules, not calibrated forecast
probabilities. A modest train-derived class-balanced fit yields validation F1
.38475, CE 1.15402, moderate/large recall 3.35%/19.11%. Specific removal of five
level/history features worsens validation. A binary >=20% fit still has a large
ranking gap (train/validation AUC .928/.633). This does not isolate a single cause.

Frozen fixed-model age slices reveal weak first-five-minute >=20% ranking
(AUC .5493, prevalence 24.86%) versus 15–60-minute AUC .8070. Different slice
populations and exposed validation prevent claiming a validated age policy.
Age already is an input; no young-coin exclusion or target change was adopted.
These findings motivate conditional early-age analysis rather than more blind
architecture/parameter search. No next fit is automatically scheduled.

[Detailed diagnosis](alpha/lightgbm/DIAGNOSIS_2026-10-01.md).


## 50. October 1: monotonic input transformations checked

The user approved one lightweight original-units check. Inverting amount/gap/count
log1p, return logs, and age scaling, with all features/labels/weights/settings fixed,
produced exactly identical training and validation probabilities (max difference
0.0), CE, F1 and top-bucket predictions. No evidence these transformations harm
this fixed LightGBM setup. Log-return dispersion remains the same volatility
feature; original units were reconstructed from float32 cache rather than new raw
precision. No tuning or test-cohort evaluation occurred. Original model preserved.
[Units-check result](alpha/lightgbm/UNITS_CHECK_2026-10-01.md).


## 51. October 1: mounted corpus and authorized multi-day LightGBM experiment

The user mounted Emerald and authorized execution, detailed class/probability
metrics, confusion matrices, learning and complexity curves, and ten-minute health
pulses. Nine supplied student PDFs are examples of reporting statistics only; no
prose, conclusions, model choices or instructions are borrowed.

[Executable protocol](alpha/lightgbm/MULTIDAY_PLAN_2026-10-01.md): outcome-blind
100/day sampling, 1,400 training coins Aug 10–23, 400 validation Aug 25–28, reserved
400 Aug 30–Sep 2. Full verified first-12-hour causal history; training samples up
to 1,000 active origins per coin and retains quiet rows. Existing target, opening
gate and equal-coin active/quiet weighting remain the control. Relative size and
activity features, reserve/cumulative-volume ablations, quiet-weight comparison,
and bounded one-knob complexity screens test explicit hypotheses. Fixed-round
data-size curves distinguish extra diversity from extra tree fitting. Validation
active equal-coin probability loss remains selection criterion; other scores
explain behavior. Reserve labels are decoded only after model selection freezes.

Run `alpha/generated/multiday_lightgbm_20261001_v1` has a single-owner supervisor,
resumable per-coin caches, metadata-only shard indexes and selected-page checksum
verification. Two fit threads, 10 GiB local disk reserve, ten-minute heartbeat.
Synthetic fitting/metric and context prefix-causality checks passed. Raw training
coin preparation started; this section records authorization and implementation,
not completed cohort performance. Existing raw archives and past models untouched;
no trading, paid acquisition or old GRU/RL restart.


## 52. October 1: prioritize gain precision and review structural assumptions

The user identifies weak gain-class recognition as unacceptable, requests methods
grounded in industry practice, and explicitly chooses precision/correctness first,
then expanding recall while inspecting the full tradeoff. Aggregate CE remains a
control diagnostic rather than sufficient evidence of meeting this requirement.
Existing bounded experiments may finish as controls; reserved-label preparation is
held by `structural_review_hold.json` until a gain-focused protocol is frozen.

Saved full-control validation threshold diagnostics reveal both decision-rule and
signal problems: >=20% recall can rise from .0899 to .4683 at precision .2313, but
>=50% precision catches only .0308 of those outcomes. These exposed-validation
sweeps are optimistic diagnostics, not adopted rules or independent results.
Moderate-gain PR behavior is weaker. No claim imbalance alone or one architecture
explains the problem. Next compare chronological inner-fold threshold policies,
cost-sensitive objectives and gain-focused task structure after targeted causal
feature/measurement audits. Precision/recall frontiers, coverage, distinct coin/day
support and stability govern assessment; correctness alone does not prove returns.
[Structural review and primary sources](alpha/lightgbm/GAIN_STRUCTURAL_REVIEW_2026-10-01.md).


## 53. October 1: bounded multi-day controls complete; gain problem persists

All 30 planned control fits completed on 1,400 training coins across 14 days and
400 validation coins across four later days. The original CE criterion selects
`tuning_confirm_1_1400` (25 context inputs, depth 8, up to 63 leaves), at 120 rounds.
Validation active equal-coin CE 1.00048, accuracy 64.99%, macro-F1 .34002.
Moderate-gain precision/recall/F1 .26151/.01947/.03624; large-gain
.41764/.10723/.17065. These exposed development scores show weak gain recognition,
not a completed precision-first solution or evidence of profitability.

Fixed-300 data-size curves improve validation loss as coin diversity increases;
the 350-coin deep-tree screen clearly worsens after its best 77 rounds while
training loss continues improving. Neither observation identifies one root cause.
Context variants and bounded tuning produce modest aggregate improvements without
solving minority recognition. The 120-round full-cohort control and 77-round
350-coin screen are different fits, not a universal optimal tree count.

[Validation report](../alpha/generated/multiday_lightgbm_20261001_v1/VALIDATION_REPORT.md)
contains eleven pink/purple figures: learning and complexity curves, confusion,
class precision/recall/F1, gain probability distributions and PR tradeoffs, plus
selected-control ranking/calibration, day/age slices and feature importance.
`validation_metrics.json` preserves active/quiet and per-coin/day/age results.
All 30 model hashes and metric invariants checked; selected cached probabilities
are finite, normalized and reproduce the saved validation loss. Raw archives and
earlier models are preserved.

Reserved evaluation is intentionally unprepared. The supervisor's `test_data`
failure is the explicit structural-review guard, not a failed training fit.
Do not restart that stage or remove the hold merely because CE selection exists.
The bounded control experiment and validation reporting are complete; independent
test reporting remains deferred. Next work is the gain-focused protocol described
in section 52, including causal audits and chronological development policies.


## 54. October 2: separate barrier LightGBM approach authorized

The user approved the recommended endpoint-versus-path audit followed by a matched
fixed-barrier gain detector, requested separate organization, and asked to record
the decision. New source folder `alpha/barrier_lightgbm`; new output folder
`alpha/generated/barrier_lightgbm_20261002_v1`.
[Protocol and implementation contract](../alpha/barrier_lightgbm/README.md).

Experimental target: +20% first, before −5%, within 300 seconds; preserve downside
first and expiration diagnostics. Compare endpoint >=20% versus upside-first binary
models on identical origins, 25 features, tree parameters and equal-coin active/quiet
weights. No automatic dynamic barriers, focal loss, per-coin model, quiet-tail removal
or outcome-based coin skipping. Existing 30-fit artifacts and raw data stay intact.

Begin with an outcome-blind 350-training-coin audit. Local scored-origin caches omit
the final five-minute price tape, so this initial audit and matched first experiment
use only origins before history end minus ten minutes, explicitly recording that
coverage limitation and float32 execution-mark boundary uncertainty. Do not silently
pretend these are complete raw swap tapes. No mounted archive required for this
stage. First-touch labels retain true transaction ordering, complete 300-second
lookahead within that prefix and no fixed tick cap. Audit implementation is separate
from training; measured results are saved only when actually produced.

Chronological inner training/round selection/threshold selection use Aug 10–17,
Aug 19–20 and Aug 22–23, with full-history gaps on Aug 18 and 21. Freeze research
threshold policies before the 1,400/400-cohort confirmation. Assess precision first,
recall, coverage and coin/day consistency; report existing endpoint outcomes as well
to distinguish target changes from improved prediction. Only afterward test modest
class weighting as a separate treatment. Barrier-price touches do not prove fillable
profit. Reserved test labels remain held and the old heartbeat remains paused.

Initial audit completed on all 350 development coins (1,289,014 active origins,
224,546 quiet origins, retained prefix only). Active equal-coin endpoint >=20%
share 12.577%, upside-first share 25.723%; 19.048% of all active origins touch the
upside first but finish below +20%, while 5.902% finish >=20% after touching the
downside first. These are overlapping-origin label statistics, not trade counts
or forecast performance. They justify a controlled target comparison but do not
prove executable gains or a root cause. Source hashes verified, first-touch code
checked against exhaustive synthetic and sampled real paths. Audit report and
label comparison graph saved in the new run; new model training has not yet run.


## 55. October 2: user changes downside to -10% and authorizes a small cached run

The target is now **+20% before -10% within 300 seconds**. This supersedes section
54's -5% proposal; its measured audit remains historical. The user explicitly
requested a small run and asked whether the hard drive was necessary. All 1,400
training and 400 earlier validation caches are present locally; this pilot needs
no archive access. Cache-based execution-mark and final-ten-minute limitations
remain explicit. This authorization does not require a new raw-data reconstruction.

Run: `alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1`.
Source: `alpha/barrier_lightgbm/small_trial.py` and `small_report.py`.
Use 200 fitting coins (Aug 10–17), 50 for rounds (Aug 19–20), 50 for cutoffs
(Aug 22–23), and 50 later development coins interleaved across Aug 25–28. The first
three subsets reuse 25/day from the earlier 350-coin audit cohort, with Aug 18/21
gaps. All 350 used coins are selected without outcomes. Actual full-history ends
precede subsequent split starts. Later coins were exposed during earlier research,
so this is a development pilot, not a fresh final test.

Fit two pooled binary LightGBMs, endpoint >=20% and upside-first, with the same
25 features, origins, equal-coin 80/20 weights and fixed tree configuration.
Keep 300-round learning curves; choose rounds only on the separate round block.
Select 40/50/60/70% precision benchmark cutoffs only on the threshold block,
requiring at least 20 called coins and both days. Freeze before later validation.
Evaluate both scores against both outcomes, including a common barrier-outcome
comparison; do not compare different-target F1 as isolated improvement. Save
class metrics, confusion matrices, probabilities, PR curves, day/age slices and
whole-coin bootstrap uncertainty. Reserved labels and old artifacts stay intact.
No new feature/sampling changes, class weighting, tuning search, or full-cohort
refit are included. The older heartbeat remains paused. This section records the
authorized protocol; completion and performance require the new run's artifacts.

The pilot completed in 48.0 seconds after implementation, including local label
preparation, two fits, scoring and initial reporting. Fit times were 12.0s endpoint
and 13.6s barrier. Selected rounds: 22 / 274. Training used 127,301 active sampled
origins and 127,494 quiet origins; all are weighted by the existing coin/activity
contract. Later validation contains 145,623 active and 32,155 quiet origins.

Common-barrier AP on the 50 later coins: .354786 for endpoint-trained scores,
.514164 for barrier-trained scores, versus 30.736% barrier-positive prevalence.
The endpoint model could not qualify for a 50% common-barrier precision cutoff
on threshold development with >=20 called coins and both dates. The barrier model's
cutoff .390920 (selected before later scoring) transfers to 50.201% precision,
44.174% recall, positive F1 .469950, 27.046% equal-coin call coverage, and calls on
all 50 coins. Its separately frozen 60% policy transfers to 60.004% precision and
22.843% recall on 49 called coins. The 70% policy has only 50 called rows across
14 later coins, so its 78.2% precision / 3.5% recall is sparse descriptive evidence.

Day precision at the 50% policy varies 39.0%–62.5%; the 500-draw whole-coin
bootstrap interval is 43.4%–58.0% and does not include uncertainty from new market
days. Raw call counts are overlapping forecasts, not executable trades. The common
outcome comparison avoids interpreting easier-label prevalence as predictive gain;
different selected tree counts remain part of the two compared procedures.
No profitability, fixed 50% population precision guarantee, or fresh-test success
is established. Target-only pilot completed; no row-design or full-cohort follow-up
has been launched.

3,746 synthetic origins plus six first-touch edge cases and 3,500 real cached
origins passed brute-force verification. Independent sklearn recomputation of
loss/Brier/class metrics and frozen-policy confusion matrices passed. All 350
source hashes were verified; the reserved-label guard remains present. Five
pink/purple graphs were visually checked. Results and uncertainty are in
[the pilot report](../alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1/REPORT.md).

## 56. October 2: feature usefulness audit and explicit-history comparison

The user asks for better past context, whether a memory hybrid is possible, and
analyses identifying useful versus replaceable features. A bounded local-cache
audit is implemented in `alpha/barrier_lightgbm/feature_audit.py`, with output
`alpha/generated/barrier_feature_audit_20261002_v1`. It preserves the target pilot.
Reuse its exact 200/50/50/50 coins and weights, fixed parameters and 274 rounds.
Seven drop-group-and-refit comparisons cover current trade, age/timing/quiet,
quote reserve, lifetime context, rolling price, rolling flow, and relative activity.
Individual missingness, constant-active checks, training gain and training-only
Spearman correlations are descriptive, not automatic feature-deletion rules.

One additional fixed fit adds 10 explicit-history columns. As-of snapshots at
least 30 and 60 seconds earlier supply their 30-second return/buy share/count,
availability and extra staleness. Full cached histories are used before sampling
training origins; no future fill or fabricated young-coin history. Prefix and
tied-timestamp tests pass. This is a lag-history input experiment, not a learned
neural memory. All model/cutoff choices freeze before later diagnostic scoring.
The previously exposed later coins remain development data; reserved labels stay
closed. Single-seed differences and changing feature-subsampling realizations
limit causal attribution; no candidate is automatically adopted or feature removed.

A learned sequence encoder feeding LightGBM is a possible future hybrid. It would
require chronological training boundaries for both components and out-of-fold
scores when stacking predictions. No old GRU/RL restart or neural hybrid fit is
part of this audit. The outcome of the audit must be read from its saved results;
this section records the scope, not an assumed improvement.

The audit completed eight fits in 78.7 seconds. On the same later 50 coins,
the baseline's frozen 50%-development-precision policy produced 50.20% precision,
44.17% recall and .46995 positive F1. Added lag history produced 48.99% / 43.13%
and .45872; no improvement was demonstrated. Removing the current-trade group
produced 46.39% / 28.97% and .35663, the clearest degradation. Removing rolling
price improved AP slightly (.51858 versus .51416) but reduced policy precision
to 48.19%, so it is not an accepted precision-first improvement. No group is
automatically deleted and the original candidate remains unchanged.

Training volume30/volume120 Spearman correlation was .937 on the descriptive
sample. This identifies overlapping information, not proof either is useless.
Independent sklearn checks reproduced losses and policy metrics for all nine
variants; original baseline policies matched exactly. Paired 1,000-draw coin
bootstrap loss-change intervals: current-trade removal +.01557 to +.03339;
lag-history addition -.00064 to +.00914. These condition on fitted models and
policies, omit new-day/selection uncertainty, and are not multiplicity-adjusted.
Two graphs were visually checked. No archive access or reserved-label access.
Full inventory, all group results, diagnostics and graphs:
[feature audit report](../alpha/generated/barrier_feature_audit_20261002_v1/REPORT.md).

## 57. October 2: full-swap replay, transaction semantics and history stages

Authorized after the user mounted the archive drive. Existing model caches retain
prediction origins, not every swap. Decode every relevant pool swap in each of the
same 350 pilot coins and preserve the decoded transaction-grouped swap records
locally. Reproduce original cached features and raw digest before constructing new
features. Predict after completed transactions plus existing quiet origins; no
sampling or label change. Raw archives and previous outputs remain untouched.

Implementation: `alpha/barrier_lightgbm/history_trial.py`; output:
`alpha/generated/barrier_history_20261002_v1`. Stages are original baseline;
transaction correction; partial-history correction; broader momentum; activity
context; Bollinger context. Five new fixed 274-round fits, original tree parameters
and train/selection/later-development partitions. Policies are selected on the
earlier threshold block and frozen before later scoring. Reserved labels stay held.

Transaction stage replaces last-swap direction/size with signed-log net USD flow,
uses the full transaction price change, and corrects its elapsed-time field to
the gap since the prior transaction (the prior last-swap gap can be zero inside
multi-swap transactions). Historical summaries still incorporate every swap.
Partial-history stage corrects activity-rate comparison durations, adds coverage
fractions/full-window flags, and distinguishes missing buy share/insufficient
volatility observations from neutral values. No claim these changes improve
forecasting until evaluation. One-stage bundles and changed feature subsampling
limit attribution to individual columns.

Momentum/activity segments: last 30 seconds, preceding 30–120 seconds, preceding
120–600 seconds. Use price return per observed minute, coverage, volume/second,
transactions/second, buy share, and contrasts. Volume/buy aggregates use all swaps;
transaction counts use completed transactions. Bollinger %B/bandwidth use as-of
price marks every five seconds over 5/10 minutes, require full price history,
retain maximum staleness and flat-band indicators. No future filling. These remain
execution-price proxies rather than executable pool-price or profitability claims.

Nine synthetic prefixes, mixed buy/sell transaction net flow, transaction return,
young-duration corrections, missing history and band causality passed. Runtime
uses the existing Python 3.10 ML and RL dependency paths together (no installation);
imports of the GRU decoder/feature utilities do not restart GRU training. Drive
was transiently absent before starting; archive/header access was reverified.
No CUSUM, activity-based sampling, dynamic barriers or neural hybrid in this run.

Runtime repair: the initial mixed dependency-path process exited with SIGSEGV
while preparing coin four; the macOS crash trace identifies OpenMP barrier frames.
Preparation now runs exclusively in `.venv-rl` and fitting exclusively in
`.venv-ml`, in separate processes. No GRU model is trained. The initial protocol,
repair record and three verified prepared coins were preserved. Feature formulas
did not change in this repair; synthetic checks passed in the isolated runtime.

Preparation then verified four full histories and reproduced their original
cached features. Reading the fifth coin's archive payload raised OS error 5
(Input/output error) while the external volume still appeared mounted. No model
fit has run. Complete decoded swaps and prepared features for the first four coins
are saved locally; resume uses checksums and skips verified work. Recorded in
`barrier_history_20261002_v1/disk_incident.json`; this is a storage-read blocker,
not evidence of feature or model performance.

A bounded retry of the fifth coin succeeded (781 transactions). Preparation
resumed from verified local files. Storage instability remains unresolved; a
successful retry does not establish drive health.

The resumed process failed again with OS error 5 on coin six. Five coins are now
fully replayed and verified locally. Repeated archive-read failures block further
preparation; no fits or performance claims. No unmount, repair or write to the
external disk was attempted. Resume once the storage connection is reliable.

October 3 resume: after explicit user approval, Paragon NTFS was disabled through
its settings. Following the user's shutdown/reconnect, macOS mounted the archive
using its native `ntfs` handler, read-only with `noatime`. No Paragon checker was
running; manifest and archive-header reads succeeded. The user authorized resume.
Preparation continues from the five verified local coins, followed automatically
by separate ML-runtime fitting and reporting if every preparation check passes.
Archive writes remain forbidden. Initial sustained replay has passed coin six,
where the previous writable-driver run stopped; this does not diagnose hardware
health or prove the earlier errors were exclusively caused by Paragon.

## Verified completion — October 3, 2026

All 350 coins and 1,218,788 swaps replayed; five staged fits completed. Independent loss and per-class precision/recall/F1 checks passed for all six models; four figures visually inspected. No new read errors after switching to native read-only NTFS.

Transaction correction: precision 50.24%, recall 45.43%, positive F1 .4771 versus baseline 50.20%, 44.17%, .4700. Paired whole-coin 95% F1-change interval [-.0030, +.0173] spans zero; this is a small, uncertain improvement, not a demonstrated breakthrough. Other stages improved training fit but did not clearly improve later performance at the frozen precision-first policies. No automatic promotion.

Important support limitation: the later cohort contains only ONE multi-swap transaction origin. Its zero recall is not a meaningful subgroup estimate. This pilot cannot estimate how much the old last-swap representation harms multi-swap cases. Transaction-stage changes also alter sign encoding and the feature-subset randomness. Age-slice weights re-equalize coins independently and are not additive decompositions of the overall metrics.

Paired coin-bootstrap diagnostics are in paired_uncertainty.json; they exclude new-day/model-selection uncertainty and have no multiplicity correction. Fixed tree settings were used, so these results do not rule out other context designs or tuning.

[History experiment report](../alpha/generated/barrier_history_20261002_v1/REPORT.md).

## 58. October 3: separate dollar-volume-bar LightGBM experiment (decision only)

The user requires a separate LightGBM instance for the proposed activity-bar
approach. Preserve all current transaction-origin models, feature builders and
artifacts as controls. Fit a new independent model with its own feature schema,
bar-construction state, configuration, output directory and evaluation report;
do not overwrite or silently convert an existing model. This turn records the
decision only. No activity-bar implementation, training or tuning has started.

### What led here

The fixed +20% before -10% within five real minutes target remains the chosen
question. Full-swap history is now cached locally for all 350 pilot coins; original
reduced model caches did not preserve intermediate swaps in multi-swap transactions.
The completed history experiment corrected transaction action semantics and tested
partial-history handling, broader momentum, activity contrasts and Bollinger
context. Transaction correction gave a small uncertain improvement (precision
50.24%, recall 45.43%, F1 .4771 versus 50.20%, 44.17%, .4700). The full sequence
of additions did not demonstrate a clear precision-first improvement; final bands
stage precision 47.99%, recall 46.26%, F1 .4711. These are exposed development
results, not a final test. Only one later multi-swap origin prevents attributing
general performance failures to the last-swap issue.

### Correction to the proposed next experiment

An earlier suggestion to retain every Nth transaction row was a thinning experiment,
not a faithful test of the book's activity-bar argument. AFML chapter 2 sections
2.3.1.1–2.3.1.4 describe aggregating trades into tick, volume or dollar bars to
align sampling with a proxy for information arrival and obtain more comparable
return statistics. Transaction counts depend on fragmentation; unit volume changes
meaning as price moves, motivating dollar-value bars. Those arguments do not
guarantee better prediction in these markets. The Gaussian discussion concerns
bar-return distributions; LightGBM does not require Gaussian input features.

### Intended separate model and unresolved design choices

Build dollar-volume bars from every relevant swap, summing gross traded USD rather
than netting buys against sells for the bar-size threshold. Preserve net direction
inside bar features. Close/predict only at completed Solana transaction boundaries;
never split an atomic transaction into separately actionable predictions. Features
would summarize the latest completed bar and prior bars, retaining real elapsed
time, coin age and history availability. The target horizon stays five minutes,
not five bars. Historical replay and live querying must use the same causal rules.

Before implementation, specify bar-size selection from training data only, threshold
overshoot for multi-swap/large transactions, incomplete/quiet periods, number of
past bars, and exact minimal features. Keep dollar bars distinct from CUSUM event
sampling, which remains deferred along with volatility-scaled barriers and neural
hybrids. Wash trading can inflate gross activity; dollar bars are not automatically
an accurate measure of information in this market.

Initially use the same chronological pilot partitions and fixed LightGBM settings
where meaningful; any adjustment for changed row counts must be explicit. Compare
models at common bar-close origins to isolate representation, and separately
report changes in prediction frequency, coverage and gain opportunities skipped.
Select policy cutoffs on the earlier selection block, keep reserved labels closed,
and do not treat better F1 on a different set of origins as direct evidence of
improvement. Additional chronological confirmation is required before adoption.
Current experiment/heartbeat is complete and paused; do not restart old jobs.

### Gamma pilot authorized — October 3

The user approved implementation and a diagnostic pilot after specifying $1,000
bars, 5/10-bar context and deferring Bollinger bands. Code is separate under
`alpha/gamma`; output `alpha/generated/gamma_20261003_v1`. Gross volume includes
all relevant swaps, whole transactions stay atomic, overshoot closes one bar and
resets to zero. Predict only completed bars. Five/ten-bar context includes current
bar; unavailable full history stays missing with coverage flags. Duration and age
remain features; zero-second rates remain missing. Same +20%/-10%/300-second
transaction-end label tape and 200/50/50/50 coin partitions. Fixed 274 rounds and
prior parameters, no tuning. All eligible bar rows receive equal-coin weights;
explicitly replaces old active-row cap and active/quiet mixture. Compare frozen
transaction model at matched bar origins; select cutoffs on earlier block only.
No reserved labels or external disk required. This is a diagnostic pilot; poor
performance triggers construction/context/target/fit diagnosis, not automatic
hyperparameter search. See `alpha/gamma/README.md` and frozen run protocol.

### Gamma pilot completion — October 3

One 274-round fit completed; all 350 local swap files verified and replayed against
source price marks. Gamma yields 27,105 train / 7,544 round-selection / 8,017
threshold-selection / 7,121 later rows, representing only 139/38/28/32 coins.
Some coins never form an eligible completed $1,000 bar; no
replacement coins or reserved labels. Training uses all eligible bars, equal coin
mass; old models and outputs remain intact.

At identical later bar-close origins, Gamma probability loss .5582 and AP .3245
versus frozen transaction model .5533/.3424; train-fitted frequency baseline loss
.5725. At the fixed .50 probability cutoff, Gamma gain precision 32.54%, recall
3.46%, F1 .0625; previous model 43.31%, 4.38%, .0796. This is NOT the previous
50%-precision selected policy. Neither model satisfies the original >=20-called-
coins plus precision-floor rule on matched earlier selection rows; do not invent
a later-data threshold. Only 28 selection coins supplied bars, so the old support
rule is now more restrictive. Historical prior policies are separately reported.

Useful construction diagnosis: later raw-row median 10-bar span is just 18 seconds
(IQR 9–48s), not medium-term minutes. Median bar volume $1,058; only .56% >=$2,000.
Large overshoots are uncommon; coverage and context length deserve attention.
Training loss .4407 versus later .5582, and earlier-validation boosting curve
worsens after an early minimum while training improves: overfitting signal.
No new tuning/threshold changes or automatic adoption. Read `REPORT.md`,
`diagnosis.json`, and `construction_diagnostics.json` under the Gamma run.

Independent sklearn metrics passed; matched labels agree and previous-model
predictions match exact saved-history features on all non-training splits.
Five plots visually inspected. This single fixed pilot changes both sampling and
features, so it cannot isolate a feature-only effect. Raw origin retention (4.9%)
is not independent tradable opportunity coverage. Price proxies, overlapping
labels, single seed and development reuse remain limitations.

### Authorized $10,000 / three-bar Gamma pilot

User requested $10,000 gross-volume bars and a three-bar lookback (~$30,000 plus
overshoots), with target and tree parameters unchanged. Separate implementation
`alpha/gamma_10k`, outputs `alpha/generated/gamma_10k_3bars_20261003_v1`.
Latest-bar and lifetime features retained; replace 5/10 histories with a single
three-completed-bar summary (including latest); remove five-versus-five contrasts
rather than silently retaining longer history. Twenty inputs. Same 274 rounds,
coin partitions, threshold policy support rule, labels and atomic overshoot/reset.
No tuning. Coins lacking an eligible bar remain explicitly counted, not substituted.
Report duration and coverage before attributing score differences to improvement.

Completed and verified: 2,932 training rows/127 coins; 810 round-selection rows/36
coins; 923 threshold-selection rows/25 coins; 773 later rows/32 coins. Three full
bars span median 48 seconds (IQR 26–117.5s) across later raw rows; 58.1% under one
minute. 8.0% of later rows lack full three-bar history. Larger bars retain the same
32 later coins as the first Gamma run, with fewer origins; coverage does not by
itself establish higher quality coins.

At probability >=.50, later gain precision 29.0%, recall 4.2%, F1 .0729; no-gain F1
.8351, accuracy72.0%. Frozen transaction model at identical origins gives
60.0%/6.0%/.1090. These are fixed probability cutoffs, not selected precision-floor
policies. Neither passes existing earlier policy criteria at 50% precision.
Gamma loss .5763 versus train-fitted frequency .5774 and matched previous .5257;
AP .3332 versus matched previous .4406. Train loss .3908; earlier validation minimum
round55 then worsens to .5909 by274, but no rounds or tree parameters changed.
No direct causal comparison with prior $1,000 Gamma scores: populations differ.

Synthetic atomicity/prefix/history checks passed; source labels and frozen control
predictions independently matched all nontraining blocks. Default and attainable
policy metrics independently checked. Five figures visually inspected. Outputs
and graphs saved in `alpha/generated/gamma_10k_3bars_20261003_v1/REPORT.md`.
No automatic tuning or subsequent trial launched; prior run remains preserved.

### Controlled time-context fit at Gamma bar closes — completed

User authorized one new fit to separate input representation from training origins.
`alpha/gamma_10k/time_control.py`, output
`alpha/generated/gamma_10k_time_control_20261003_v1`. Uses the exact same hashed
Gamma matrices: 2,932 training rows, barrier labels, coin weights, splits and fixed
274-round parameters. Replace 20 bar features with the 24 transaction-corrected
time features. No acquisition, reserved labels, tuning or modifications of prior
models. Earlier-only policy selection unchanged.

On identical 773 later rows, fixed .50 probability cutoff:
- Frozen original: precision60.0%, recall6.0%, F1 .1090; loss .5257, AP .4406.
- New time control: precision43.3%, recall8.9%, F1 .1479; loss .5730, AP .3756.
- Gamma: precision29.0%, recall4.2%, F1 .0729; loss .5763, AP .3332.
None meets the original precision/support policy on earlier selection rows.

Time context improves observed classification/ranking relative to Gamma, but
loss improves only .0033 and paired 2,000-coin-bootstrap difference interval
[-.0404,+.0333] includes zero. New-control minus original loss difference +.0473,
interval[-.0151,+.1341] also includes zero. These are conditional coin intervals,
not training/day uncertainty. Do not turn this small pilot into definitive cause.
Original versus new also differs in quiet weighting and sample composition, not
only training quantity. New-control versus Gamma uses different feature schemas
and hence different feature-subsampling realizations despite fixed seed/settings.

Training coins contribute median10 rows; 38/127 supply fewer than5; 32/127 have no
positive rows. Equal-coin weighting gives one-row and226-row coins equal total
mass: an explicit assumption now worth examining. Train loss .3574 versus later
.5730; earlier validation minimum at71 then worsens. No further fit or weighting
change authorized by this finding. Independent loss/per-class/confusion checks
passed; three plots visually inspected. Report preserves all per-coin support.

### Authorized Gamma $1,000 / 20-bar lookback

User approved returning to $1,000 bars with one 20-bar lookback (~$20,000 plus
overshoots), fixed target/274 rounds/tree parameters. Separate `alpha/gamma_1k20`
and `alpha/generated/gamma_1k_20bars_20261003_v1`. Latest-bar/lifetime inputs retained;
20-bar summaries replace 5/10 summaries and contrasts (20 total columns).
No early stopping/tuning in this fit. Exact source indices, labels, weights and
control features must match original $1,000 Gamma rows before fitting, allowing a
direct same-origin comparison. Warm-up rows remain, history missing until20 bars.
Earlier policy selection unchanged; no reserved labels or external-drive reads.

Completed and verified $1,000/20-bar pilot. Exact original $1,000 rows, source
indices, labels, weights and control matrices matched across all four partitions:
27,105 training rows/139 coins, 7,121 later rows/32 coins. Full20-bar history on
6,527 later rows; median36s, IQR19–92s, 90th percentile458.4s;67.4% under60s.
At fixed .50 probability cutoff, gain precision27.3%, recall2.1%, F1 .0389 versus
original5/10-bar Gamma32.5%/3.5%/.0625. Later loss .5607 versus .5582; AP .3156
versus .3245. Paired coin loss-change95% interval[-.00238,+.00791] includes zero.
This specific longer-window representation did not improve measured performance;
not proof longer history is useless. It replaces short windows and contrasts,
rather than augmenting them, and changes feature-subsampling realization.

Earlier loss minimum64 rounds, final274 loss .5736; training loss .4529. Fixed
274rounds retained as requested; no tuning/early stopping or new policy relaxation.
Matched labels/control predictions independently verified on nontraining blocks;
sklearn metrics verified; five plots visually inspected. Prior artifacts untouched.
Report: `alpha/generated/gamma_1k_20bars_20261003_v1/REPORT.md`.

### Gamma early stopping only — completed

User approved addressing overfitting before adding broader context. Separate
`alpha/gamma_1k20/early_stop.py`, output
`alpha/generated/gamma_1k20_earlystop_20261003_v1`. Exact same $1,000/20-bar matrices,
labels, equal-coin weights, parameters and seed. Early stopping patience30, max274,
minimum earlier-round-selection equal-coin binary loss; selected64 rounds.
No later selection, feature changes, reserved labels, or policy relaxation.
Independent check confirms model predictions exactly match the first64 rounds
of the previous274-round model. One fit, all prior artifacts preserved.

Train loss .5147 versus prior .4529; later .5559 versus .5607. Gap decreases;
observed loss improves .00482, paired coin95% interval[-.01544,+.00499] includes zero.
AP .3114 versus .3156. At probability .50, equal-coin precision88.5%, recall0.50%,
F1 .0099: only12 called rows across8 coins,9 true3 false (raw precision75%). Do not
present the weighted precision spike as a robust policy or trading win rate.
No earlier cutoff meets original support/precision criteria. Early stopping helps
limit fitting but has not solved gain recognition. Wider-context idea not yet
implemented in this isolated check. Independent metrics passed; two figures
visually inspected. Source hashes, frozen selection, and diagnostics saved.

## 59. Zeta: return to the frozen transaction-corrected time-context model

User named the50.2% precision/45.4% recall/.477F1 model Zeta and requested thorough
improvement research. Zeta is exactly the `transaction` stage artifact from
`alpha/generated/barrier_history_20261002_v1/transaction.txt`, not Gamma or the
Bollinger stage. Cutoff .3873603373740043; identity pinned in
`alpha/zeta/BASELINE.json`. All historical models preserved, no deployment.

Research and read-only audit completed October3. See
`alpha/zeta/RESEARCH_2026-10-03.md` for sourced evidence and proposed experiments.
No Zeta training, new threshold selection, archive access or reserved labels.
The model is transaction-event/quiet-update driven with clock-window features,
not a regular time-bar model. Twenty-four inputs and274 inherited rounds.

Important clarified measurement: headline metrics are ACTIVE/EQUAL-COIN weighted.
Same frozen calls pooled over raw rows give precision40.61%, recall21.18%,F1 .2784.
This is a different evaluation population, not a newly discovered model change.
Later precision byday46.1%,39.5%,61.4%,53.3%; conditional coin-bootstrap95% headline
precision interval43.5–57.9%. Repeated calls overlap:23,536 calls occupy167 greedily
spaced300s call windows, not167 independent trades or an effective-sample estimate.

Zeta training is not Gamma-sparse:127,301 active+127,494 quiet rows; median958.5
active rows/coin, minimum22, none under5. Active positive prevalence31.9%; quiet
.66%. Do not transplant Gamma's sparse-coin or extreme-minority narrative.
274 rounds were selected on the earlier uncorrected barrier model, not newly
optimized for Zeta. Proposed first fit is Zeta-specific early stopping; then a
bounded six-setting complexity comparison with fixed rows/features/weights and
precision-first policies. Other proposed tests: normalized overlap/uniqueness
weights; prior-liquidity-relative flow; minimal burst/gap shape; isolated history
semantics corrections. Full prior activity/momentum/bands bundles already failed
to improve precision-first results, so do not blindly repeat them.

Research emphasizes chronological/grouped evaluation, active-vs-quiet reporting,
raw vs weighted metrics, conditional uncertainty, repeatable forward validation,
and label-price semantics. More precise hypotheses and sources are in the report.
No generic promise that calibration, imbalance weighting, CUSUM, extra features,
or tree changes improve this market. Existing raw caches contain a transaction
size/prior-reserve ratio excluded from Zeta and available for an isolated test.
Pool-price reconstruction may require historical raw archives; do not confuse
current contract formulas with historical data or modify labels silently.
Gamma experimentation is paused as direction; no background job started.

## 60. Zeta scaling completed — October 4, 2026

Fixed 24 transaction-corrected time-context features, 274 rounds and original parameters; target +20% before -10% within 300 seconds. Nested 200/1,000/5,000 training coins across eight days; 500 cutoff-selection coins; frozen models and cutoffs evaluated on the same 1,000 coins, 250 each August 25–28. All headline metrics use active origins and equal-coin weighting.

| Training coins | Gain precision | Gain recall | Gain F1 | Probability loss | Reduction vs train-frequency baseline |
|---|---:|---:|---:|---:|---:|
| 200 | 50.99% | 45.98% | .484 | .5594 | 10.47% |
| 1,000 | 50.07% | 52.91% | .515 | .5475 | 12.39% |
| 5,000 | 50.55% | 52.79% | .516 | .5460 | 12.63% |

Most improvement occurs by 1,000 coins. The paired coin-bootstrap 95% interval for 5,000-minus-1,000 F1 is [-.0009,+.0048]; fixed settings show diminishing improvement, not a proof of an intrinsic prediction ceiling. Four evaluation days do not establish broad regime stability or executable profitability.

User authorized outcome-blind same-day replacements for unreadable evaluation shards; original ordering, 250/day and frozen policies retained. August 27 p010 excluded; detailed candidate records remain in exclusions.json. Apple NTFS remained read-only; no raw repairs/writes. Old reserved labels remain held.

All model hashes/cutoffs and independent sklearn per-class metrics, accuracy and probability loss verified. Sixteen charts visually inspected, including learning curves, confusion matrices, PR/ROC, calibration, feature diagnostics, paired uncertainty and sampled resources. Training gain includes quiet rows and does not establish incremental feature usefulness. Resource snapshots are not peak-memory measurements; 200-coin recovery runtime excluded from fit-runtime chart.

Report: `alpha/generated/zeta_scale_20261003_v1/REPORT.md`. Independent verification: `INDEPENDENT_VERIFICATION.json`; paired intervals: `paired_differences.json`. No tuning or feature changes performed. Large local raw-swap cache remains deferred per user decision.

## 61. Zeta adaptive tuning — October 4, authorized

User approved40-trial TPE search with two chronological folds, two concurrent fits, early stopping, top3 confirmation and final frozen comparison. Exact data, parameters, ranking and cutoff contract: `alpha/zeta/TUNE_PLAN_2026-10-04.md`. Separate output `alpha/generated/zeta_tune_20261004_v1`. Existing cached24 features only; equal-coin metrics; Aug23 final cutoff; Aug25–28 reused benchmark; Aug30–Sep2 held. Fold1 capped-row validation and chronological label-horizon purge documented. No source archive access required.

October 4 follow-up: user emphasized smart triage and comprehensive charts/metrics/learning and complexity curves. Mandatory report checklist added to tuning plan, including bounded development-only controlled complexity diagnostics (at most10 additional fold fits) after winner freeze, without changing selected model. Initial report module is a starting point, not completion.


Zeta adaptive tuning completed and verified October 4: frozen 550-round model on reused Aug25–28 benchmark achieved active equal-coin precision48.41%, recall60.17%, F1.5366 versus fixed5000 50.55%/52.79%/.5165. Probability loss .5460→.5398; loss reduction versus training-frequency baseline12.63%→13.61%. Recall/F1 improved on each of four days. Full report: `alpha/generated/zeta_tune_20261004_v1/REPORT.md`, 25 visually checked figures, independent metrics and FINAL_VERIFIED.json. Ten development-only complexity fits favor higher tested leaf/depth capacity at fixed rounds; min-leaf changes mixed across folds. Search had27 unique settings/40trials; confirmation bug repeated one config at seed17, so planned top3 distinct confirmation was not achieved. No winner/cutoff changes after benchmark; Aug30–Sep2 labels unopened. No profitability claim.


Fresh reserved evaluation completed October4:1,000 coins,250/day Aug30–Sep2; both frozen models/cutoffs unchanged. Active equal-coin tuned P48.27/R62.34/F1.5441, fixed5000 P51.00/R52.77/F1.5187; loss .54276 versus .54896. Recall/F1 improvement and precision decline repeat on all4days. Independently verified coin hashes, model hashes, metrics/day slices/paired intervals and visually inspected graph. No unreadable-shard substitutions;98non-SOL/372opening-buy≥100SOL exclusions use existing rules. Report alpha/generated/zeta_unseen_20261004_v1/REPORT.md. Aug30–Sep2 now exposed; do not call these untouched again. No retuning, cutoff changes or profitability claim.


## 62. Thorough Zeta freeze — October4

October 5 live-pilot decisions are recorded in `alpha/zeta/LIVE_PILOT_PLAN_2026-10-05.md`: $0.50 per entry, $10 initial trading bankroll, $5 maximum committed acquisition capital including pending buys, separate $5 fee budget. User accepts full $10 trading loss and requests notification on exhaustion. Measure actual fees, slippage, latency, fills, failures, capital constraints and net results. Bulk external-drive archiving deferred; own-order recovery and execution measurements required. This records decisions, not a live launch; frozen model unchanged.

User requested reconstructable preservation. Independent local snapshot `alpha/frozen/zeta_20261004_v1` contains19283files (~3.4GB), exact models/cutoffs, prepared scaling/tuning/fresh data, historicalpilot/replay evidence, source and environment inventories. `RECONSTRUCTION.md` documents inputs/labels/features/weights/splits/search/bugs/results/execution limits and recovery commands. Allfilechecksums and1000savedpredictions verified. Optionalstandalonerefit helper supplied, not run. `alpha/zeta/FROZEN_CURRENT.json` pins manifest/modelhash. Bundle is local, not an off-device backup; rawexternalarchives andvirtualenvbinaries not copied. Currentmodel remains research-only; no jobs restarted.


Fresh tuned Zeta timestamp replay: user authorized whole-second timestamp sorting across1000Aug30–Sep2coins,1dollarperyes/global100dollaracquisitioncap. Run alpha/generated/zeta_unseen_replay_20261004_v1.552028closedpositions, gross25838.20; extremecoin contributes18450.05. Ledger-removal sensitivity leaves550379positions,gross7388.15. Same deterministic mint ties and reverse sensitivity, nextactiveentry/observedexit, nofee/latency/cashmodel. Frozenmodelunchanged. Existingcapped_replay.candidates parameterized to accept source/predictions/cutoff with unchangeddefaults; oldartifacts and readonlycheckpoint untouched.
