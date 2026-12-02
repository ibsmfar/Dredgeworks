# Kill Trenches: Strategy 1 Research Dossier

Last updated: 2026-08-11 EDT  
Status: Strategy 1, as currently specified, failed forward validation and is not authorized for real-capital deployment. The data, infrastructure, and open research questions remain valuable.

## 1. Purpose of this document

This is the self-contained record of the problem we set out to solve, the assumptions we rejected, the software we built, the data we collected, the behavior of the sophisticated wallet labeled `2CQ`, every major Strategy 1 experiment, the forward failure, the execution investigation, and the remaining research paths. It is intentionally redundant and chronological so the project can be resumed without relying on chat history.

The primary watched wallet is:

`2CQgjcdNEo7WtbQLpJTAVcC3Ga61pNvRDTgP5grzctFG`

No result in this dossier is authorization to trade. All Strategy 1 execution discussed here is replay, simulation, benchmarking with a disposable wallet, or paper trading unless explicitly stated otherwise.

## 2. The market model

### 2.1 The environment is adversarial

New Solana launch markets are not modeled as an innocent random walk populated by independent retail traders. They are a zero-sum extraction environment containing:

- deployers launching disposable coins;
- operators distributing supply across many wallets;
- bundled buys intended to manufacture the appearance of broad demand;
- snipers, launch bots, scalpers, copy bots, and searchers;
- wallets that rotate when tracked;
- creators selling from related wallets rather than the named deployer;
- participants paying large priority fees or tips for ordering;
- news and endorsements that can change flow abruptly;
- rugs and liquidity collapses that jump through stop prices;
- a very small minority of sustained or unusually profitable launches.

“Organic participation” is not a useful default assumption. Fifty visible wallets can be one operation. Volume can be manufactured. A wallet address is an execution identity, not necessarily a person or durable operator identity.

### 2.2 Volume remains the first arbiter, but not edge

Volume is attention and therefore remains the first thing worth measuring. It tells us where money and adversaries are active. It does not tell us:

- who controls the volume;
- whether the same entity is buying through many wallets;
- whether the volume is the setup for an unload;
- whether the remaining move is accessible after detection;
- whether a later buyer can exit at the quoted price;
- whether another pool's simultaneous activity represents actual capital rotation.

The original broad DEX-flow visualization inferred liquidity movement from volume changes. That assumption was rejected. A large coin can mechanically sell off while an unrelated new launch rises, and every new launch mechanically begins with accelerating relative activity. Correlated volume changes do not establish wallet-level rotation. Market-cap and age grouping reduce the error but do not solve causal attribution.

The closest observable evidence of capital movement is transaction- and wallet-level flow. Even that must account for rotating wallets, bundled identities, transfers, funding relationships, and hidden supply.

### 2.3 Two broad coin regimes

We separated:

1. New-pair launches, where the relevant window can be milliseconds to minutes and almost everything is ephemeral.
2. Older survivors, from hours to days or weeks old, where liquidity rotation, momentum, news, and protocol narratives unfold more slowly.

Strategy 1 concerns only the first regime. The 4-hour Heiken Ashi, copy-signal, and news strategies are separate and appear near the end of this document.

### 2.4 Concrete definition of edge

Edge is not accuracy, a high win rate, a visually attractive cluster, or the ability to predict peak market cap. For a defined policy and information set:

`edge per attempt = E[realized sale proceeds - purchase cost - fees - tips - slippage - failed-transaction costs]`

For multiple strategies:

`expected portfolio P&L per unit time = sum(frequency_i × net expectancy_i × deployed capital_i)`

This must then be adjusted for overlapping positions, correlated losses, capital lock-up, capacity, and drawdown. A winner can offset many losses, so trades are evaluated as a portfolio sequence as well as individually. A positive backtest cell found after repeated searching is a hypothesis, not edge. Edge requires unseen forward survival and executable fills.

## 3. Core operating ethos: harvesting beneath the ice

The strategy metaphor is Inuit mussel harvesting beneath Arctic ice during low tide. There is a brief opening in a lethal environment. The objective is not to remain for the whole move or prove the coin is good. It is to enter only while a measurable opening exists, take a modest harvest, and leave before the operator unload, liquidity collapse, or incoming tide closes the exit.

Operational implications:

- missed trades cost nothing;
- time in position is exposure to ruin;
- a stop is only a trigger, not a guaranteed price;
- capacity matters because our own trade moves the curve;
- one large gap-through loss can erase many scalps;
- the entry must leave enough *remaining executable* upside, not merely predict a high eventual peak;
- speed is part of the strategy, not an implementation detail.

## 4. Initial hypotheses and rejected shortcuts

### 4.1 “Buy high-volume launches”

Rejected. Blindly buying launches was decisively negative under every realistic version tested. Volume-only ranking also failed out of time. Volume identifies the battleground; it does not identify which side will be harvested.

### 4.2 “Survives Y seconds, therefore buy”

Useful as a segmentation feature, insufficient as a strategy. Activity after four to ten seconds greatly increased the probability of a higher eventual peak, but gap-through losses and post-entry reversals overwhelmed fixed-target scalp policies.

### 4.3 “Many wallets means broadening attention”

Rejected as naive. Address count is retained as a tape-shape feature, never interpreted as independent people. Bundling can manufacture wallet breadth.

### 4.4 “Track the named deployer and exit when it sells”

Rejected. Visible named-deployer exits fired rarely, cut some continuing winners, and cannot see inventory distributed among related wallets. Both tested creator-sale variants lost money.

### 4.5 “A profitable deployer implies a profitable follower trade”

Rejected. The operator may own free or hidden inventory, control the launch, know the exit, and enter before us. Operator profitability does not imply that a later curve buyer has positive expectancy.

### 4.6 “Copy 2CQ”

Rejected as a direct strategy. 2CQ is often finished within about five seconds and frequently buys in the creation slot. Its observable purchase arrives after much of its advantage has already been consumed. It remains useful as a behavioral label and research teacher.

## 5. Software built

The workspace is `/Users/ibrahim/anon_code/kill_trenches`.

### 5.1 Language choice

The latency-sensitive collector and wallet watcher are Rust. Rust was retained over Go because this path benefits from predictable low overhead and the Solana ecosystem's Rust types, while readability is maintained through separated modules. Python is used for offline statistics, machine learning, replay, and reporting.

### 5.2 Main collector

Important source files:

- `src/main.rs`: process setup and graceful shutdown;
- `src/config.rs`: environment configuration;
- `src/collector.rs`: WebSocket lifecycle and dynamic subscriptions;
- `src/decoder.rs`: Pump Anchor-event decoding;
- `src/storage.rs` and `src/storage/schema.sql`: SQLite persistence;
- `src/model.rs`: transport models.

The collector:

- discovers Pump.fun creates through Pump's mint-authority PDA;
- decodes create, trade, completion, and migration events;
- dynamically watches newly created bonding curves;
- stores exact curve states for a bounded period;
- retains full transaction detail only during strategically important windows;
- uses SQLite WAL mode, Zstandard compression, exact decimal text for on-chain `u64` values, signature deduplication, reconnect/backoff, and bounded queues;
- can run standard `logsSubscribe` on Helius Free or `transactionSubscribe` on Developer+;
- records commitment provenance (`processed`, `confirmed`, or `finalized`).

The decoder is pinned to `pump-rust-client` 0.1.10 generated from Pump's published Anchor IDL. Unknown discriminators are ignored rather than guessed. Recognized malformed events become decode warnings.

### 5.3 Main database schema

`raw_transactions`

- signature, slot, transaction index, local observation time and commitment;
- compressed raw notification and payload kind;
- capture scope.

`raw_transaction_targets`

- records whether a notification came from launch discovery, a watched mint, or whole-program capture.

`launches`

- mint, bonding curve, named user and creator;
- name, symbol, URI and token program;
- initial virtual and real reserves, supply and quote mint;
- Mayhem and cashback flags;
- signature, slot and intra-slot transaction index.

`trades`

- mint, user, creator and buy/sell direction;
- exact token and quote amounts;
- post-trade virtual and real reserves;
- protocol, creator, cashback and buyback fee fields;
- signature, slot, transaction index and log index.

`curve_snapshots`

- raw bonding-curve account bytes;
- normalized reserves, supply, completion, creator and mode fields;
- observation time, slot and commitment.

`trade_fee_shares`, `completions`, `migrations`, and `decode_warnings` preserve the corresponding normalized events and provenance.

### 5.4 Independent wallet watcher

Important files:

- `watcher/src/stream.rs`: successful-transaction subscription (`failed: false`);
- `watcher/src/storage.rs`: wallet cash-flow and P&L inference;
- `watcher/src/config.rs`: wallet list and stream settings;
- `watcher/wallets_2cq.txt`: isolated primary wallet list;
- `watcher/wallets_secondary.txt`: other supplied research wallets.

The watcher records:

- complete compressed transaction notifications;
- slot, transaction index, observation time, fee, compute and programs;
- native SOL and wrapped-SOL changes;
- SPL-token balance changes;
- conservative buy/sell inference when exactly one non-native token moves opposite the net SOL flow;
- session cost basis, remaining position and realized P&L when basis is known.

It does not claim P&L when historical inventory or multi-token flow makes attribution unsafe. Native and wrapped SOL are combined so wrapping is not mistaken for a trade. Cash flow includes on-transaction fees, priority spend, tips, and rent effects. Separate SOL-only transactions need forensic attribution.

### 5.5 Analysis system

The Python package under `analysis/killtrenches_analysis` includes:

- leakage-safe feature extraction;
- trajectory and outcome construction;
- HDBSCAN clustering with chronological train/test assignment;
- wallet and signer relationship graphs;
- supervised temporal ranking;
- latency-aware first-touch replay;
- fixed-target and trailing-runner matrices;
- condition ablations;
- reserve-aware position sizing;
- live forward multi-size paper simulation.

The analysis contract separates decision-time features from future outcomes. HDBSCAN is fitted on the earlier partition only and assigns later launches out of sample. Future peak and survival never enter the feature matrix.

### 5.6 Paper engine

The current multi-size paper engine is `analysis/killtrenches_analysis/live_strategy1.py`. It cannot sign or submit transactions. It reads the collector and watcher databases, evaluates Strategy 1 causally, models constant-product entry/exit impact at four sizes, and records runs, candidates, positions, and trades in a separate ledger.

The supervisor is `scripts/run_strategy1_live_5h.sh`. It starts the collector, 2CQ watcher, paper engine and `caffeinate`, verifies process health and sleep assertions, and uses graceful signals so Rust drains SQLite queues.

## 6. Collection-policy evolution and Helius cost control

### 6.1 The wasteful beginning

The first implementation listened too broadly. A full Pump-program or full per-mint transaction stream returns enormous repeated log payloads, including failed transactions and transactions irrelevant to the launch episodes under study. One 108-minute run consumed roughly 120,000 credits.

Observed credit checkpoints during optimization included:

- 153,976 total before a ten-minute test;
- 168,388 after it, about 14,412 additional credits;
- 178,290 after a later compact-subscription test, about 9,902 additional credits;
- after moving Developer `transactionSubscribe` to `failed: false`, a comparable short test used about 2,998 credits.

At one point failed transactions represented approximately 93.8% of incoming messages. Excluding them was the dominant immediate saving and did not remove successful launch/trade information required by the strategy.

### 6.2 Tiered capture

The final principle was: preserve exact curve state continuously for the short research horizon, but retain expensive transaction detail only where it can answer wallet/operator questions.

The collector therefore evolved to:

1. subscribe upstream only to create transactions using the mint-authority PDA;
2. decode each new mint;
3. subscribe to compact bonding-curve account updates for that mint;
4. keep detailed per-mint transactions briefly;
5. extend/burst detail for candidates, promotions, completion, or a deterministic control sample;
6. exclude failed transactions at the server-side subscription filter.

Compact curve updates preserve price, reserves, supply, liquidity and completion. What they do not preserve is full wallet/account/instruction context for every later trade. That tradeoff is acceptable for path replay but creates limits for operator forensics.

### 6.3 Latest five-hour configuration

The final forward collector used:

- `launches_and_followup` scope;
- Helius `transactionSubscribe` at `processed` commitment;
- successful transactions only;
- 120 seconds of compact curve watching;
- 30 seconds of detailed launch/candidate activity;
- no random full-detail control sample;
- a 15-second detail burst after a 1.40x promotion;
- loopback UDP wake-up after durable SQLite commit.

This configuration prioritized the 60-second paper horizon and reduced credit waste. It intentionally does not provide ten-minute full transaction history for every mint.

## 7. Data collected

As measured after the forward experiment:

- total project `data/`: approximately 10.58 GB decimal, or 9.85 GiB;
- databases: approximately 10.57 GB;
- logs: approximately 4.4 MB;
- latest tagged forward collection: approximately 3.43 GB;
- analysis artifacts: approximately 140 MB.

Largest databases:

- `data/kill_trenches.sqlite`: approximately 4.50 GB;
- `data/strategy1_live5h_20260811T203203Z.sqlite`: approximately 3.43 GB;
- `data/strategy1_10h_20260811T045152Z.sqlite`: approximately 2.63 GB.

The nominal ten-hour synchronized run was interrupted by macOS sleep. Its reliable continuous overlap was 5.142 hours and contained 8,121 overlap launches. The completed collector database held 8,456 launches, 460,593 raw transactions, 220,157 decoded trades, and 328,403 curve snapshots.

The later exact five-hour analysis window contained:

- 11,259 launches;
- 558,660 distinct raw transactions;
- 248,506 decoded trade rows across 10,360 mints;
- 1,864 2CQ wallet transactions;
- 441 2CQ buy events across 403 mints;
- 367 2CQ-bought mints that matched newly observed launches in the main collector.

## 8. Early broad-launch research

### 8.1 Fifteen-minute and multi-hour observations

The first runs established that many coins die in seconds while a smaller group sustains activity long enough to produce large percentage moves. “Dead on arrival” can result from serial launch testing, failed manufactured attention, an immediate operator extraction, or a launch created for incentives other than a durable market. The data alone cannot assign motive.

The important correction was that eventual peak market cap is not the same as harvestable post-entry upside. A coin can touch a high peak before our transaction lands or cross a target and rug before our sell lands.

### 8.2 Unsupervised learning

HDBSCAN and PCA were used to segment launch episodes by early flow, timing, wallet concentration, curve shape, launcher metadata and repeated participation. A representative 15-second run used 40 features, 8,456 launches, a 70/30 chronological split, 52 clusters, and a 10-component representation explaining about 95.8% of feature variance.

The clusters exposed distinct behavioral regimes, but no cluster had positive modeled mean return in both train and test under the original executable policy. Visually attractive high-peak clusters often suffered approximately 90% median drawdowns. Clustering is useful for regime discovery and compression, not a buy signal.

### 8.3 Supervised ranking

On the 6.8-hour, 10,345-launch research set:

- buy-everything mean modeled net return was -7.31%;
- only 9.09% hit +40%;
- 18.00% hit the modeled stop;
- a supervised model achieved chronological ROC-AUC 0.867;
- four walk-forward AUCs ranged from 0.816 to 0.888;
- nevertheless the pooled walk-forward top 1% returned -8.56%;
- volume-only top 1% returned -4.99%.

This established a central lesson: the market has predictable structure, but predictive classification is not automatically profitable execution.

In a later synchronized universe, an out-of-time first-second ranker produced an interesting but unvalidated tail:

- top 1%: 24 trades, +7.98% optimistic mean simulated net;
- top 2%: 48 trades, +5.12%;
- top 5%: 119 trades, -2.91%.

That replay still assumed cleaner first-touch execution than the live market provides, so it remains a research lead rather than deployable edge.

## 9. Wallet-watcher discovery

### 9.1 Supplied wallets

The original supplied set contained:

- `2CQgjcdNEo7WtbQLpJTAVcC3Ga61pNvRDTgP5grzctFG`
- `H8UKNvUeaqpVT7DZ8TXJVreSQEXDjTA7fEv8hjD3FzHm`
- `6szYcVRMxwBWM9z4FLjufqw2Ce66d1C328bgSXkgncxv`
- `FcvvJvHU1jk5Y5JqjsuoSwzqgiqTAdxmzbggYmVQWJMD`
- `9ryBR3SnxgGPhWsKvsfxuNHUCTt6tSpLe8wrKCShXLaq`
- *(one additional public vanity address omitted)*

One address was supplied twice. The watcher stores these only as addresses; no real-world identity is asserted.

### 9.2 First 2.075-hour sample

2CQ produced:

- 452 transactions;
- 371 inferred token trades;
- 89 fully exited coins;
- 228.813 SOL bought and 249.017 SOL received;
- +20.204 SOL raw realized cash P&L;
- 46/89 winning coins;
- median size 2.019 SOL;
- median first sale after 0.81 seconds;
- median full exit after 4.88 seconds.

The best coin earned +6.223 SOL, but removing it still left about +13.98 SOL. The behavior was an automated launch sniper/scalper, not a conventional momentum holder.

During an 81-minute collector overlap, 2CQ chose 58 of 2,019 launches, or 2.87%, and made +13.414 SOL on those 58. That was the first direct evidence that a watched actor was profitably filtering the firehose.

### 9.3 Other wallets

Across the later clean segment:

- `H8UK…FzHm`: 15 completed trips, 10 wins, +7.620 SOL, median size 4.005 SOL, 13.75-second median hold;
- `n…m5zS`: 27 trips, 17 wins, +9.540 SOL, median size 10.278 SOL, 17.80-second hold;
- `Fcvv…WJMD`: five trips, five wins, +3.342 SOL, but too small a sample;
- `6szY…ncxv`: one loss of 0.745 SOL;
- `9ry…hXLaq`: no completed trades.

Overlap with 2CQ was tiny, so these were not simple 2CQ copytraders in the observed windows.

## 10. What we learned about 2CQ selection

### 10.1 Selectivity is real

In the latest five-hour overlap, 2CQ bought 367 of 11,259 newly observed launches, about 3.26%. It rejected 10,892.

The rejected-launch peak distribution over the 120-second watch was:

| Peak market cap | Rejected coins | Share |
|---|---:|---:|
| Under $5k | 9,474 | 86.98% |
| $5k–$7.5k | 755 | 6.93% |
| $7.5k–$10k | 251 | 2.30% |
| $10k–$15k | 172 | 1.58% |
| $15k–$25k | 95 | 0.87% |
| $25k–$50k | 134 | 1.23% |
| $50k+ | 11 | 0.10% |

Only 3.78% of rejected launches reached $10k, 2.20% reached $15k, and 43.11% had no observed activity at or after four seconds. In comparison, 22.3% of 2CQ-bought overlap launches reached $10k. Selection therefore enriched the moderate-runner probability by roughly sixfold.

2CQ nevertheless missed all 11 launches that exceeded $50k in this particular five-hour window. It is not trying to identify every ultimate winner.

### 10.2 Mayhem

2CQ rejected every observed Mayhem launch in both major synchronized samples:

- 0 of 235 in the earlier overlap;
- 0 of 1,175 in the later clean segment.

Mayhem is treated here only as Pump's on-chain launch-mode category. Its economic mechanics are less important than the replicated fact that this wallet systematically avoided it.

### 10.3 Launcher metadata

The early sample suggested a strong J7/RapidLaunch and cashback interaction:

- RapidLaunch cashback: 7/35 selected;
- J7 cashback: 24/316 selected;
- those 31 selections earned +13.405 SOL on 72.883 SOL deployed;
- generic-IPFS cashback did not share the result.

This concentration did not replicate later. Profit became distributed across metadata sources. Launcher URI is therefore a regime-specific fingerprint, not a durable standalone rule.

### 10.4 Stable launch-transaction fingerprint

A more stable descriptive subset was:

1. non-Mayhem;
2. no more than one earlier creator launch visible in the collection window;
3. at least 2 SOL of buy volume inside the create transaction.

It produced nearly identical 2CQ selection rates:

- earlier: 29/251, or 11.55%;
- later: 78/664, or 11.75%;
- baseline non-Mayhem selection was only about 3%.

It still leaves 88% of matching launches rejected. It describes part of the hunting ground but is not the decisive filter.

### 10.5 Modeling 2CQ's choice

Static metadata alone performed poorly out of time: ROC-AUC about 0.55.

A richer model limited to information in the create transaction—creator recency, initial creator buy, payer spend, account/instruction shape, program set, fees, compute, and metadata host—achieved:

- ROC-AUC 0.826;
- average precision 0.088 against a 0.027 baseline;
- top-`k` precision 8.8%, about 3.2 times baseline.

Adding the first second of tape raised ROC-AUC to 0.873 and top-`k` precision to 24.6%. That cannot explain same-slot decisions because 2CQ had often already entered and helped create the tape. It is useful for later regime classification only.

## 11. 2CQ entry infrastructure and timing

### 11.1 Latest five-hour ordering

Among 367 launch-matched first buys:

- 254, or 69.2%, landed in the creation slot;
- 113 landed in later slots;
- none landed before the creation slot;
- none shared the create transaction signature;
- every same-slot buy was a separate transaction ordered after creation;
- the median same-slot gap was 145.5 transaction positions;
- p10/p90 gaps were 39 and 419 positions;
- observed range was 4–971 transactions after create.

The local observed-time delta had a 38 ms median, but 13 values were negative because launch and watcher messages traveled through separate streams and commits. Those timestamps are not a trustworthy end-to-end latency benchmark. Intra-slot transaction ordering is the reliable evidence.

### 11.2 Earlier infrastructure evidence

In the clean synchronized segment:

- 214/221 buys used durable nonce accounts;
- the wallet rotated among three nonce accounts;
- median buy transaction fee was 0.01051 SOL;
- p90 buy fee was 0.08497 SOL;
- explicit tips inside buys totaled 8.597 SOL;
- 42 nearby compute-only transactions cost another 19.721 SOL.

This is consistent with prebuilt transactions, aggressive inclusion spending, and a direct or validator-adjacent delivery path.

### 11.3 What same-slot entry does and does not prove

A Solana slot is roughly a 400 ms leader-production window. Transactions within it have a precise order and later transactions can use state created earlier in the same slot.

Our evidence is consistent with:

```text
leader executes Pump create
→ validator-adjacent/post-execution feed exposes it
→ local precomputed filter runs
→ prepared buy is signed/dispatched
→ direct TPU, staked, Jito, or specialized router path reaches leader
→ buy executes later in the same slot
```

This does not require a public mempool. It also does not prove private pre-execution order flow. Other possible explanations include a launchpad feed, creator cooperation, leaked/preknown mint addresses, a block engine, or an operator relationship.

The same-slot transactions being separate and usually dozens to hundreds of positions after create makes ultra-fast post-create reaction sufficient in principle. Pre-creation information remains possible but unproven.

### 11.4 Nozomi and “pre-shred”

Nozomi by Temporal is an optimized transaction-submission router. Its documentation says it routes through self-hosted nodes, staked connections, and Jito bundles, provides regional endpoints, and requires at least a 0.001 SOL tip per transaction. This primarily improves the outbound path.

“Pre-shred” refers to information received before ordinary Turbine shred/block propagation reaches downstream RPC consumers. That improves the inbound signal path and can be a private/validator-adjacent advantage. A fast router alone does not solve slow signal delivery.

Sub-50 ms to a nearby router is plausible with a regional VPS, warm persistent connection, prebuilt transaction and local signing. It must not be confused with trigger-to-execution or trigger-to-processed-confirmation latency.

## 12. 2CQ exits and P&L

### 12.1 Exit state machine

Earlier clean observations showed:

- median first sell 1.217 seconds after entry;
- median complete exit 4.396 seconds;
- median first slice 40% of inventory;
- winners first sold sooner, retained more inventory, used more slices, and held longer;
- losers sold a larger first slice and exited rapidly.

The wallet kills negative first response and scales out of positive response. This asymmetric exit machine is central to its edge.

Across the latest 397 complete episodes, median full hold was 4.926 seconds, mean 78.6 seconds, and p90 21.65 seconds. The mean is distorted by a small slow tail.

### 12.2 Effective market cap at exit

For 361 completed positions with matching launch supply, effective market cap was reconstructed from actual SOL flow divided by tokens transacted, using $77.97/SOL:

- median effective entry: $3,802;
- median first sell: $3,983;
- median aggregate/weighted exit: $3,877;
- median final sell: $3,631;
- 69.3% of final exits were below $5k;
- 90.3% were below $10k;
- 95.8% were below $15k.

2CQ is usually not waiting for a $10k–$50k expansion. It harvests a brief flow burst around the launch's low market cap and is frequently fully out near or below its average entry market cap.

### 12.3 Latest five-hour profitability

Several accounting views must be kept distinct:

- realized P&L events with known basis summed to approximately +84.865 SOL;
- 397 complete flat round trips had approximately +87.051 SOL of cash P&L;
- all recognized token-event cash flow was approximately +86.182 SOL;
- six incomplete positions had approximately -0.869 SOL net cash flow at cutoff;
- the wallet's raw SOL plus wrapped-SOL movement was about +23.540 SOL because 99 unmatched transactions moved about -62.642 SOL net without a simple token trade.

Those unmatched movements were mostly SOL-only outflows and can include treasury transfers, funding, separate compute/priority transactions, tips, or other infrastructure activity. They should neither be blindly charged as trading loss nor ignored as free. Even the raw wallet-balance view remained strongly positive during the window.

For the 397 completed trips:

- 200 were profitable, a 50.4% win rate;
- median return was approximately +0.16%;
- arithmetic mean return was approximately +6.5%;
- top five winners contributed 25.3% of total profit;
- top ten contributed 42.2%;
- removing the top ten still left approximately +50.35 SOL.

The result was asymmetric but not a one-trade accident.

### 12.4 Selection versus execution

Among those complete episodes:

- the 61 coins satisfying our later Strategy 1 observable filters earned 2CQ +25.811 SOL, with +10.44% mean and +4.49% median return;
- the other 336 earned +61.240 SOL, with +5.81% mean but -0.43% median return.

Our “better” subset was genuinely better for 2CQ, so selection mattered. But 2CQ remained profitable broadly outside it.

Timing mattered more for replication. A counterfactual using the same selected coins and 2CQ's final-exit timing, but entering and exiting behind it with a 0.10 SOL constant-product trade and 4% modeled costs, produced approximately:

- 200 ms behind: -1.83% mean;
- 500 ms behind: -4.20% mean;
- one second behind: -3.15% mean.

These are approximate reserve-path counterfactuals, not live fills, but they show how rapidly the accessible edge decays. The best current interpretation is: selection tells 2CQ where to attack; infrastructure and exit execution capture the profit.

## 13. Strategy 1 evolution

### 13.1 Original broad policy

The first formal policy entered around 15 seconds and tested +40%/-20% with a five-minute horizon and 6% costs. It lost about 7.31% per launch. Timing, target, and latency grids did not rescue buy-everything.

### 13.2 Initial 2CQ paper arm

An early guarded arm waited until age five seconds and required:

- an observed 2CQ buy;
- a non-2CQ trade in the preceding second;
- at least 3 SOL and three non-2CQ wallets in the first second;
- more than 25% of 2CQ's original position remaining;
- one-second entry/exit latency;
- +20%/-20%/30-second exits;
- 6% round-trip cost.

It produced three early trades with +9.07% but 39 later trades near flat/negative. It was not robust.

### 13.3 Harvest matrix

Two non-overlapping synchronized windows—53 earlier and 196 later 2CQ-selected launches—were replayed across:

- decisions at 3, 5 and 7 seconds;
- 250 ms, 500 ms and one-second latency each way;
- fixed tiny/moderate/patient exits;
- 2%, 4%, and 6% costs;
- selectors using 2CQ alone, recent buying, dense first-second flow, prior deployer outcomes, visible extraction, and confluence.

Ordinary arms were not profitable across both windows. A narrow prior-$15k deployer cell appeared positive but failed neighboring timing assumptions.

### 13.4 Uncapped runner and seven-second retuning

Allowing rare winners to run was more promising than fixed targets. The eventual historical candidate required:

1. observe a 2CQ buy in a new Pump.fun launch;
2. reject Mayhem;
3. require the named creator to have a prior launch peak of at least $15k;
4. at age seven seconds, require at least one non-2CQ buy in the preceding second;
5. wait one additional second for entry, normally entering around age eight seconds;
6. trigger a hard exit at -8%;
7. after +15%, arm a 15% drawdown trailing exit;
8. time out after 60 seconds;
9. apply one second of exit latency and retain gap-through;
10. charge 4% all-in modeled round-trip cost.

Historical replay across 33 qualifying trades returned:

- +$1.049 using $1 stakes;
- +3.18% mean per attempt;
- six early trades at +8.30%;
- 27 later trades at +2.04%;
- worst fills of -16.8% and -21.4% despite the -8% trigger.

This result was selected after repeated tuning and was explicitly designated forward-paper only.

### 13.5 Ablations

With the same entries/exits and $1 stakes:

- neither deployer history nor recent buy: 245 trades, -$14.42, -5.88% mean;
- prior-$15k history only: 55 trades, -$1.61, -2.93%;
- recent buy only: 113 trades, -$4.06, -3.60%;
- both: 33 trades, +$1.05, +3.18%.

The apparent historical pocket existed only at the intersection. That interaction was the hypothesis tested forward.

### 13.6 Stop and exit variants

- -2% hard stop: -$0.65 over 33 attempts, -1.97% mean; rejected because normal volatility triggered it and gap-through remained severe.
- 30% trail with 2x full cap: approximately flat, +0.05% mean.
- 30% trail with 3x cap: +$0.88, +2.66% mean.
- recover principal at 2x and run the rest: +$0.45, +1.36%.
- exit on visible named-creator sale: approximately -3.9% to -4.2%; rejected.

The primary 15% trail remained the historical leader. The 3x/30% variant was retained only as a secondary paper idea.

### 13.7 Historical position-size sweep

Using actual curve reserves and 4% modeled cost:

| Size | Combined historical mean | Later-sample mean | Later p90 curve impact |
|---|---:|---:|---:|
| 0.10 SOL | +2.68% | +1.52% | 0.66% |
| 0.15 SOL | +2.43% | +1.26% | 0.99% |
| 0.20 SOL | +2.18% | +1.01% | 1.32% |
| 0.325 SOL | +1.56% | +0.37% | 2.13% |

The combined dollar optimum near 0.325 SOL depended on the unusually strong early sample. Preliminary paper capacity was set at the smaller of 0.15 SOL or 0.5% of virtual quote reserve, with 0.20 SOL as an experimental ceiling. Real forward testing was supposed to begin far smaller.

## 14. Forward five-hour validation

### 14.1 Intended experiment

The test launched the collector, 2CQ watcher, and one paper engine simultaneously. The paper engine applied the final seven-second Strategy 1 rule to four sizes:

- 0.10 SOL;
- 0.15 SOL;
- 0.20 SOL;
- 0.325 SOL.

No real transactions were submitted.

### 14.2 Operational defects

The forward run exposed two software/orchestration bugs:

1. Repeated 2CQ buys of the same mint attempted to insert the same `(run_id, mint)` candidate twice, causing a SQLite unique-constraint crash.
2. `launchctl submit` treated the supervisor as a keep-alive service and restarted the entire five-hour timer after each paper-engine failure.

A timestamp cursor could also skip wallet events committed after the cursor advanced. It was replaced with a SQLite insertion-order (`rowid`) cursor. Duplicate 2CQ buys are now explicitly ignored after the first signal per mint. Nineteen Python tests pass after the fixes.

The main and watcher databases remained useful across the original five-hour wall-clock window. The authoritative result was reconstructed causally from that captured window rather than pretending the process was one clean uninterrupted live ledger. The strict ledger itself closed 37 trades and left one position open at a crash; it performed even worse than the complete reconstruction.

### 14.3 Authoritative forward result

The full original five-hour window produced 62 causally replayable Strategy 1 trades:

| Size | Trades | Wins | Mean net return | Median net return | Total P&L |
|---|---:|---:|---:|---:|---:|
| 0.10 SOL | 62 | 19 | **-3.09%** | -12.04% | -0.1913 SOL |
| 0.15 SOL | 62 | 19 | **-3.31%** | -12.31% | -0.3077 SOL |
| 0.20 SOL | 62 | 19 | **-3.53%** | -12.57% | -0.4379 SOL |
| 0.325 SOL | 62 | 19 | **-4.08%** | -13.23% | -0.8227 SOL |

At 0.10 SOL:

- win rate was 30.65%;
- profit factor was 0.744;
- 37 exits were hard-stop triggers;
- 19 were trailing exits;
- six timed out;
- larger sizes worsened results through curve impact.

The directly scored 37-trade subset lost in every one of its five hourly buckets. Its hard-stop trades averaged roughly -14.8%, confirming that an -8% trigger is not an -8% fill.

### 14.4 Verdict

The historical +3.18% did not survive forward data. Position size was not the central problem. Signal quality, entry delay, and gap-through losses were. Smaller size merely reduced the dollars lost.

Strategy 1 in its current form is rejected for real trading. Further tuning of the same narrow timing rule on this forward set would convert the failed test into another training set and invite overfitting.

## 15. Execution benchmarks

### 15.1 Helius Sender

Ten harmless mainnet transactions from a disposable wallet through Helius Sender's Newark SWQOS-only endpoint produced:

- 10/10 successful landings;
- 0.45 ms median local construction/signing;
- 44.06 ms median HTTP acknowledgment;
- 463.11 ms median confirmed observation;
- one or two slots from blockhash context;
- 0.000300 SOL total cost for the ten tests.

This measured a simple warmed submission path, not a contested Pump buy.

### 15.2 Processed observation

A paired launch probe found processed delivery about 298 ms earlier than confirmed at the median. A controlled Sender transaction reached the processed wallet watcher about 187 ms after local submission; the SQLite commit and loopback paper wake followed approximately one millisecond later.

The commonly quoted “190 ms” therefore refers to our observed submission-to-processed-watcher path, not necessarily detection-to-leader receipt or execution.

### 15.3 Same-slot competitiveness

Our counterfactual showed the same selected coins became negative even 200 ms behind 2CQ. Specialized competitors can plausibly reach a nearby router in under 50 ms, but router acknowledgment is not inclusion. Competitive same-slot performance also depends on:

- when the signal becomes available;
- physical/network region;
- warm persistent connections;
- cached blockhash and account state;
- prebuilt instruction templates;
- local signing and decision time;
- direct/staked/Jito/TPU routing;
- priority fee and tip;
- account contention and leader scheduling;
- slippage bounds and transaction failure behavior.

Owning or colocating with a leader validator is the theoretical low-latency extreme. Maintaining a private mempool is not required for same-slot reaction, and was considered financially unjustified for this project.

## 16. Why 2CQ wins while the follower loses

The evidence supports a combined edge:

1. **Selection:** it buys only about 3% of launches and enriches strongly for non-dead moderate runners.
2. **Prepared infrastructure:** durable nonces, aggressive fees/tips and likely specialized routing.
3. **Ordering:** roughly 69% of measured buys land in the create slot.
4. **Position sizing:** typical positions are large enough for meaningful absolute P&L but tuned to available flow.
5. **Exit state machine:** immediate de-risking of negative response and sliced retention of positive response.
6. **Possible unavailable information:** complete creator/funder history, operator clusters, private launch feeds, preknown mint addresses, or private order flow remain possible.

The data does not let us assign exact percentages to selection versus speed. It does show both matter, and that delayed imitation loses.

## 17. Known limitations and traps

### 17.1 Observation time is not execution time

Collector timestamps are local receipt/commit times. Independent WebSocket paths can reorder them by milliseconds. Use slot and transaction index for chain ordering.

### 17.2 Processed commitment

Processed is fastest but can theoretically disappear in a fork. Stored commitment fields prevent it from being confused with confirmed history.

### 17.3 Limited detailed coverage

Compact curve snapshots preserve path and capacity but not every trader/account/program detail. Dynamic subscription after create can miss the earliest same-slot surrounding transactions.

### 17.4 Hidden identity

Wallet rotation, bundled wallets, funders, durable nonce authorities and related fee recipients mean address-level history is not operator-level history. Graph edges are evidence, not ownership declarations.

### 17.5 Creator history

“Prior launch” often means prior launches visible in our collection, not the creator's complete lifetime. A fresh address can belong to a serial operator.

### 17.6 P&L attribution

Token round-trip cash flow can include in-transaction fees and tips. SOL-only transactions can be priority infrastructure, transfers, treasury movement or unrelated activity. Unknown off-wallet rebates and private arrangements are invisible.

### 17.7 Fixed SOL/USD

Dollar market caps in the latest comparisons use $77.97/SOL for consistent normalization. They are approximate and should not be mixed with another conversion without relabeling.

### 17.8 Peak horizon

Latest rejected-coin peak buckets cover the 120-second bonding-curve watch. They are not lifetime all-venue peaks after migration.

### 17.9 Multiple testing

The seven-second historical pocket was found after exploring many neighboring rules. Forward failure is therefore more informative than its original backtest success.

### 17.10 Market response to our size

Constant-product impact models mechanical curve slippage. It cannot model adversaries reacting to our visible transaction, transaction failure, sandwiching, altered future order flow, or inability to sell during contention.

## 18. Current decision

Hang up the gloves on direct same-slot imitation of 2CQ with current resources. The first-slot battlefield rewards information and routing infrastructure that we do not presently intend to finance, and the observable follower signal failed forward testing.

Do not discard:

- the collector;
- compact curve history;
- wallet watcher;
- operator/funder graph work;
- the labeled selected-versus-rejected dataset;
- slower-horizon strategies where 190 ms is not fatal.

2CQ should be used as a label for studying regimes, not as a live buy alert.

## 19. If Strategy 1 is revisited

Do not restart by tuning the seven-second rule. Begin with a new falsifiable question.

High-value questions:

1. Can create-transaction-only features isolate a much smaller group with positive *later-entry* expectancy?
2. Can creator, payer, funder, nonce-authority, fee-recipient, metadata and transaction-shape graphs identify operators across rotated wallets?
3. What distinguishes 2CQ's profitable selections from its losing selections before its buy?
4. What distinguishes the 11 rejected launches that exceeded $50k from the 10,881 other rejects, using only causal early information?
5. Is there a second entry window after 2CQ and the initial bundle fully exit?
6. Can flow-decay, reserve acceleration, sell concentration and operator-inventory estimates create a reliable escape rule?
7. Does a slower 5–30 second confirmation regime survive true entry/exit latency and all costs on fresh data?
8. Can rejected-launch survivors be ranked without using future activity or 2CQ-induced tape?

Required protocol:

- freeze features, filters and exits before collecting the validation set;
- use a new database window;
- model actual reserve impact at each size;
- keep gap-through and missed fills;
- report the whole portfolio sequence and maximum drawdown;
- separate discovery, validation and final untouched test periods;
- reject a strategy that requires exact millisecond tuning;
- do not deploy capital because one rare winner repairs an overfit sample.

## 20. Separate future strategy families

These are not evidence from Strategy 1 and must use separate datasets.

### Strategy 2: older-coin Heiken Ashi momentum flip

After a series of red 4-hour Heiken Ashi candles, test the first or second green candle as a momentum reversal in older survivors. Also test one- and two-hour variants. Signals must use closed candles to avoid lookahead. Segment by age, liquidity, market cap, volume and drawdown.

### Strategy 3: significant-wallet follower scalp

Buy shortly after a meaningful wallet and sell into the followers it attracts. This is likely crowded and may have no residual edge. Wallet rotation and latency are central failure modes. Do not assume a historically profitable wallet remains profitable.

### Strategy 4: news-driven volume shock

Trade sudden new or old coin volume caused by a concrete external event. For older coins, assume the burst is sold quickly. For new coins, a sufficiently strong event can overwhelm insider sells temporarily. Strategy 3 and 4 overlap when a prominent wallet's buy is itself the news.

### Strategy 4A: exceptional-volume trend mode

When attention is unusually persistent, do not force a fixed scalp exit. Test riding five-minute Heiken Ashi momentum until the exceptional trend ends. This must be recognized causally as a separate regime, not used to rationalize a missed exit.

## 21. Primary artifacts and reproducibility map

### Core notes

- `Strategy1.txt`: last pre-forward Strategy 1 specification;
- `strategy.txt`: all strategy families and execution benchmark;
- `main_objectives.txt`: durable project objectives;
- this dossier: chronology and current verdict.

### Collector and watcher findings

- `analysis/artifacts/watcher-20260811T041734Z/FINDINGS.md`
- `analysis/artifacts/watcher-20260811T041734Z/SELECTION_ANALYSIS.md`
- `analysis/artifacts/combined-20260811/FINDINGS.md`
- `data/RUN_10H_20260811T045152Z.md`

### Strategy matrices

- `analysis/artifacts/strategy1-20260811T035158Z/FINDINGS.md`
- `analysis/artifacts/harvest-matrix-20260811/FINDINGS.md`
- `analysis/artifacts/harvest-matrix-20260811/matrix.csv`
- `analysis/artifacts/harvest-matrix-20260811/runner_matrix.csv`
- `analysis/artifacts/harvest-matrix-20260811/runner_variants.csv`
- `analysis/artifacts/harvest-matrix-20260811/size_sweep_refined.csv`

### Latest forward artifacts

- `data/strategy1_live5h_20260811T203203Z.sqlite`
- `data/watcher_2cq_live5h_20260811T203203Z.sqlite`
- `data/paper_strategy1_sizes_live5h_20260811T203203Z.sqlite`
- `analysis/artifacts/forward5h_size_sweep.csv`
- `analysis/artifacts/forward5h_unbought_peak_buckets.csv`
- `analysis/artifacts/forward5h_2cq_exit_mcaps.csv`
- `analysis/artifacts/forward5h_2cq_effective_exit_mcaps.csv`

### Historical data

- `data/kill_trenches.sqlite`
- `data/strategy1_10h_20260811T045152Z.sqlite`
- `data/watcher_2cq_10h_20260811T045152Z.sqlite`
- `data/watcher_secondary_20260811T045624Z.sqlite`
- `data/deployer_outcomes_seed.json`

## 22. Final summary

The market is not random. Repeatable operator behavior, launch-transaction structure, and early tape contain predictive information. A sophisticated wallet demonstrated substantial profitability and non-random selection across multiple samples. We successfully built infrastructure that captures launches, curve paths, wallet flow, transaction ordering, metadata fingerprints, costs, and causal replay data at manageable Helius usage.

The tested follower strategy nevertheless failed. Historical +3% average expectancy reversed to approximately -3% to -4% across 62 forward trades depending on size. The sophisticated actor normally enters in or near the creation slot, begins exiting almost immediately, and is usually fully out around a $3.6k effective market cap. Delaying its same choices by even roughly 200 ms erased the modeled edge.

The honest conclusion is not that no opportunity exists. It is that Strategy 1's current harvest window belongs to actors with better information delivery, ordering, and exit machinery. Any future work must either discover a later window that remains open to us or move to a slower regime where decision quality, rather than microsecond proximity to the leader, determines the outcome.
