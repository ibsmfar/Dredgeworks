# Alpha: research rationale, forecasting design, and trading-system specification

**Document date:** September 16, 2026, America/Toronto.  
**Repository:** `/Users/ibrahim/anon_code/kill_trenches`  
**Status:** Conversation-derived design and research plan, not an implemented or validated strategy.  
**Historical corpus:** Emerald.  
**Strategy name:** Alpha, explicitly chosen by the user.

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

- [Continuous corpus README](acquisition_sprint_20260907/continuous_first12h/README.md)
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
