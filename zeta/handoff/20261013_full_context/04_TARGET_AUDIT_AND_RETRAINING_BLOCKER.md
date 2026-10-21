# Zeta target audit and retraining blocker

## Established defect

The old model predicts whether future recorded swap-average execution prices reach +20% before −10% relative to the latest completed swap's average execution price, within five minutes. The latest trader's average paid price is not the marginal price available after that trade. A large buy pays progressively higher prices along the curve. Its average can be100 while the pool left afterward is118.34, with our later small purchase around119.83 including fees. Even immediate entry cannot buy at that already-consumed average.

This is not solely movement in the0.864-second modeled delay. In the concrete checked example the signal and buy arrival had the SAME recorded state. Nor did the corrected simulation forget to apply historical swap#10: it used the post-transaction reserves. Training labels used a different reference. The gap exists before we submit a trade.

Primarily a target/measurement problem. Feature insufficiency has not been established. Historical average execution prices can still be useful inputs; they should not define available entry or future quote marks for the corrected target. Whether existing features can predict corrected outcomes is an empirical future fit, not a current result.

## Exact example

Coin Duz5NLo5cyLPFrPiocsu7Cq4ovbUg8yBhbGxvBPWpump, lot1997, signalstate10750=arrivalstate10750.

| Price quantity | Raw lamports per raw token | Relative scale |
|---|---:|---:|
| Signal-swap average | .00018932718535601663 | 100 |
| Post-swap marginal pool quote | .00022404300975784443 | 118.3364 |
| Actual modeled spent/token | .00022687805466410873 | 119.8338 |

Historical average to post-swap quote factor1.183364181623189; recorded movement during entry delay1.0; prior own mutation1.0; our fee/impact factor1.0126540208030974. Original upper first-touch delay145s; modeled net trade return−86.6311%. This single example does not describe all trades but rules out explaining its19.8% gap by our tiny buy impact or observed delay.

Across old-label-positive losing trades, median actual entry cost/token versus signal-average ratio was1.211336 for Zeta1,1.198338 for equal_coin,1.152058 for unnormalized. These ratios combine effects; do not call every gap latency. Median factors across samples should not be multiplied and presented as a median total.

## Exact old label versus trade mapping

Initial signal events are inserted before fills/MTM events, in cohort coin order and active feature-row order. Lot ID is the initial positive-signal serial. Reconstructing calls at the fixed cutoff gives `mapping[lot-1]` with exact coin, active_j, cache row, label, outcome, touch delay, score and age. Validate signal timestamp, source age, original Pool quote/token output and saved score threshold for every attempt. This eliminates the earlier mistaken claim that equal-second signals could not be matched to exact feature rows.

Original caches use historical average price calculated from net AMM quote/raw tokens. Features logreturn_since_start matches tape-price ratios after anchoring at the first active cache origin. A prior check anchored at tape.price[0] failed because first tape transaction and multi-swap reference can differ; corrected relative-ratio check passed all1,264 closed strict-rate trades with max float error2.288e−7. Do not reintroduce absolute first-price equality as a requirement.

At fixed0.5% development cutoffs, same actual completed trades:

| Model | Trades | Original positive labels | Net winners | Original-positive net losses |
|---|---:|---:|---:|---:|
| Zeta1 | 473 | 361 /76.32% | 172 /36.36% | 197 |
| Equal coin | 361 | 274 /75.90% | 129 /35.73% | 147 |
| Unnormalized | 430 | 313 /72.79% | 157 /36.51% | 161 |

Zeta1 positive labels split164wins/197losses; negatives8wins/104losses. Equal positive127/147, negatives2/85. Unnormalized positive152/161, negatives5/112. Original positive-label losers already nonpositive before AMM/network fees:185/197,137/147,150/161. AMM flips12/10/10; network flips0/0/1. Fees are critical to dollar EV, but not most of the old-positive versus trading-win discrepancy.

Labels can also touch upper before modeled entry. Counts among original positives138/361,103/274,101/313; among their losing subset82/197,63/147,63/161. These often have touch_delay0 with whole-second timing; do not claim exact subsecond causal latency from that observation. Upper-trigger losing exits also reveal swap-mark versus exit-pool divergence.

## Corrected diagnostic definition

Question: after the signal transaction has completed, does the consistent marginal pool price rise20% before falling10%, within300seconds?

For transaction state i, price=(physicalquote_lamports+recordedvirtualquote_lamports)/rawtokenreserves. Start at the post-signal-transaction state. Future marks use the SAME formula for every subsequent ordered transaction, including non-swap state observations that affect known pools. Include later transactions in the same recorded second; exclude states before the origin. Search future rows through age+300 inclusive. First upper =1; first lower =−1; no touch =0. Invalid origin or any unknown state before a first touch/timeout, or incomplete horizon, yields−100 unknown. Binary target would be outcome==1, with unknown excluded rather than labeled negative.

Diagnostic labels intentionally exclude ticket size, fees, individual/cumulative own impact and latency. This preserves a simple price opportunity question and isolates the price-reference defect. It is not a finite-size executable-net-return target and not a downside guarantee. A subsequent protocol must decide exactly how to align quiet decision rows and transactions in original training. The audit covers active decisions, not a complete corrected active-plus-quiet training matrix.

Coverage uses verified source start/end, not simply the last swap timestamp. A quiet tail is not necessarily missing data if the archived source coverage is complete. All3,967,655 active Genesis origins were known under this rule; unknown0. That finding cannot be transferred to missing training histories.

## Audit result and independent checks

All1,000 local tapes and original feature caches passed saved SHA checks and source/origin metadata checks. The batch segment-tree first-touch query passed282 synthetic/boundary checks and19,911 independent direct scans of real horizons. A separate control used old swap-average marks with the SAME query engine/order/horizon and reproduced every cached original outcome exactly:3,967,655/3,967,655. Therefore the changes are attributable to the price basis rather than aggregation or a search bug.

| Same completed trades | Original positive | Corrected positive | Net win | Old positives removed |
|---|---:|---:|---:|---:|
| Zeta1 | 76.32% | 34.67% | 36.36% | 197/361 |
| Equal coin | 75.90% | 36.57% | 35.73% | 142/274 |
| Unnormalized | 72.79% | 36.05% | 36.51% | 158/313 |

Corrected-positive trades had net wins153/164=93.29%,123/132=93.18%,144/155=92.90%. This is retrospective label/outcome agreement, NOT93% predictive precision, NOT a tradable filter known at entry, and NOT a new strategy PnL. All current trades, admissions, return values, model scores and cutoffs are unchanged.

Across the entire active corpus, original positives1,136,166 and corrected1,131,594.43,343 old positives disappear;38,771 old negatives become positive. Total prevalence barely changes. The dramatic disagreement is concentrated among selected signals/trades; do not conclude half of all corpus positives were wrong.

All called Genesis signals, equal original coin mass, at0.5% development cutoffs: original precision74.2264→57.2567%; equal_coin77.8829→59.5591%; unnormalized77.1934→57.9322%. These ALL signal values differ from admitted completed-trade values because liquidity/pending/winner gates and cash select a subset. They also differ from963evaluation classifier metrics. Preserve denominators.

Audit source directory: `/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_postswap_label_audit_20261013_v1`. Contains audit.py,control.py,present.py,PROTOCOL,REPORT,CONTROL,COMPLETE,status,run.log,coins/{mint}.npz,Audit.html,label_audit.png. Per-coin files hold active indices, old labels/outcomes, corrected outcomes, and touch-state indices. The complete report has exact closed-trade and nine model/rate comparisons plus all signal comparisons; selected aggregate copies are in this handoff.

## What this establishes and does not

It strongly explains the old-label versus actual simulated win-rate gap. It does not make existing negative PnL positive, prove another model will learn the corrected opportunity, guarantee stop-loss fills, or establish a fresh market edge. It also does not resolve the simulator's use of historical average marks for exit triggers; the diagnostic intentionally did not alter that kernel. Reconcile future execution semantics separately before treating new labels as realized payoffs.

The user asked if this really matters despite entry less than a second later. Explain average paid versus end price with the100/118.34/119.83 example. Avoid reverting to a vague all-latency explanation. The user has now asked to preserve everything for a next agent, not to fit a new model immediately.

## Local retraining availability audit

Checked local generated data, Alpha caches, data, ML folders and acquisition metadata; symlink directories skipped. NPZ schemas inspected without decompressing complete matrices. Original feature caches exist for all4,992train/468selection/963evaluation coins; compact severity summaries exist for all6,423. Features contain the old price-derived channels; severity stores worst_return,multiplier,crossing_return,one_second_mark_return,endpoint_return,crossing_age. It does NOT retain full chronological physical/virtual pool prices or reserve histories.

Zeta2 has6,500 per-coin caches covering all6,423 retained identities. They store original features/origins and six scenario-specific outcomes/status/netreturns/entry/exit/tokens/cost/proceeds/observed counts. Those conditional result summaries do NOT determine a new first-touch path, consistent future pool prices, or corrected four-second severity. Retiming/relabeling from those summaries would invent missing information.

Full decoded Genesis tapes exist for1,000different coins:zerooverlap with retained train/selection/evaluation. Older RL reserve trajectories overlap a few coins, but source completeness/order/virtual-reserve semantics/origin parity are not established; they do not supply the full cohort. Local legacy raw_page_spool window IDs matched zero retained cohort coins. Indexed exact_transactions queries by mint and original time window in both local universe.sqlite and live_stream.sqlite matched zero required source rows. Live_stream metadata includes many cohort mints but transaction rows cover an unrelated narrow time interval; mint metadata alone is not history coverage.

Other older unrelated strategy raw caches were bounded-sampled; the availability report does not pretend every historical cache/blob was exhaustively decoded or every byte nonexistent. The defensible result is insufficient VERIFIED local data for corrected training, not a metaphysical guarantee no useful fragment exists anywhere. Preserve that qualification.

Inventory: `/Users/ibrahim/anon_code/kill_trenches/zeta/generated/relabel_local_availability_20261013_v1/{REPORT,INVENTORY,RAW_SPOOL_MATCHES,LOCAL_DB_MATCHES}.json`. No external access, fit, source preparation, or RPC occurred.

## Conditional next implementation steps

First establish a verified allowed local source for the full training/development/evaluation pool paths or explicitly authorize a different principled cohort. Do not quietly train on the1,000exposedGenesiscoins because they happen to have tapes. Do not recover/archive-read the protected drive without separately changed authorization.

Define a separate corrected-target protocol, not an in-place rewrite of Zeta1/3 artifacts. Pin identity, features, coverage, causal decision origin, price formula, upper/lower/horizon, quiet-row handling, invalid states, same-second order and source hashes. If retaining severity weighting, recompute stop crossings and four-second minima on corrected paths; old severity multipliers are target-dependent. Decide baseline corrected-label fit versus weighted variants explicitly; do not add extra models merely because old instructions mentioned two variants.

Verify baseline old-label parity and revised target calculations on source data before fitting. Keep existing features initially for a clean target-change comparison; investigate feature adequacy only after the target is coherent. If future features change, freeze a separate protocol and causal audit. Select new cutoffs on development data for a predeclared policy/objective, preserving comparison signal-rate fairness. Do not treat weighted scores as probabilities.

After a specifically authorized fit, evaluate classification under the new target and replay outcomes with clearly defined trigger quotes/fees/cash/concentration. Use held-out/fresh confirmation only after mechanics are fixed. None of these steps has been executed by this handoff. Missing training paths, complete quiet-origin definition, simulator trigger consistency and empirical predictability remain open dependencies.
