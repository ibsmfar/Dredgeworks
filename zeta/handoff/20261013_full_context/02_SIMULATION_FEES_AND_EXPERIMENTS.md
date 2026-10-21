# Zeta simulation fees and experiments

## Why the replay conclusions kept changing

There were multiple different kernels. Accounting checks proved arithmetic reconciled inside each version; they did not prove that version was a realistic counterfactual. The agent previously overstated what those checks settled. Keep version identity beside every result.

First overlay version repeatedly loaded new historical reserves and added accumulated hypothetical token/SOL deltas from our orders. It could create negative combined reserves incompatible with the recorded historical trajectory. Rejected sells were then retained indefinitely after a single attempt, producing artificial unresolved inventory and capital lockups. The audit reconstructed 981 unresolved positions across 18 books; every failure was `Shared overlay incompatible with historical reserves`, rather than proof of physical pool exhaustion. Historical unmodified pools could quote those inventories, but those independent quotes were not consistent replacement fills. Larger tickets worsened the artifact, so early $5 failures were not evidence that $5 universally moves a healthy deep pool too much.

The simple replacement priced each hypothetical buy and sell independently against the latest recorded pool snapshot. It removed negative overlay reserves and persistent exit abandonment, but independent simultaneous fills could reuse the same liquidity repeatedly. It also discarded own-order effects. No exits required retry in those completed replacement books; the implementation retained explicit retry behavior for nonfillable exits. A quoted fill, a submitted failed sell, and an unsent invalid quote are different and must not receive invented fees.

The later corrected kernel shares mutated reserves among our sequential fills against the SAME recorded transaction state. Our buy removes tokens and ADDS physical SOL (net input plus retained LP fee). Our sell adds tokens and removes physical SOL net of retained LP fee. It prevents 100 same-state sales all receiving the first sale's output. A subsequent historical state resets the approximation to the newly observed pool state. That reset still discards persistent own impact; it is not a fully reconstructed market with other traders responding to our orders.

Local tapes contain reserve snapshots, times, fee rates, and historical swap-average prices. They do not preserve all historical order amounts needed for exact sequential counterfactual reconstruction in the tape arrays. Original raw source transactions would contain more information but are not locally available for all coins. Do not invent order amounts from market cap or assume liquidity is universally proportional to market cap.

## Controlled accounting reconciliation

Same fixed strategy and inputs, $10/$1,000 equal_coin, approximately $1,345.23 difference between old optimistic and corrected books:

| Accounting diagnostic | Net PnL |
|---|---:|
| Independent buys and sells | +$836.81 |
| Sequential buys only | +$324.77 |
| Sequential sells only | −$499.38 |
| Sequential buys and sells | −$508.43 |

Order-averaged attribution assigned −$260.54 to buy mutation and −$1,084.69 to sell mutation, including downstream admission/cash interactions. These are ablations, not independently executable policies. Direct sell sequencing on the new cohort explains −$414.89; remaining changes include which trades enter, quantities, trigger timing and cash availability.

All 3,480 new fills were independently recomputed. For one H8mr coin, 96 same-state sells faced $8,797.62 physical quote plus $1,792.74 virtual quote: independent proceeds $1,244.71 versus shared sequential $1,113.74, a $130.97 overstatement. Sixteen own buys in another checked batch added $158.42 SOL-side value, raising physical quote from $8,536.64 to $8,695.05; buys were not removing quote liquidity.

More rejected buys can follow because preceding own buys increase quote cost and reduce token output relative to the original signal quote. A 1% minimum-output constraint then fails. The earlier comparison reported failed buys increasing from 349 to 2,909; retain the relevant run scopes before reusing that count. A submitted failed buy pays its network fee; it does not pay a successful AMM trade fee. Cash and admission changes mean ticket-size books need not have equal trade counts even with the same model signals.

## Pool state and integer execution math

Use the latest known historical state at or before execution time, not the next future swap. Each pool stores raw token reserves, physical quote lamports, recorded virtual quote, LP/protocol/creator/cashback basis points. Prices and raw amounts must preserve token decimals and order. Decode validates event arithmetic, then takes physical balances from actual postTokenBalances. Unknown/invalid states are not filled by assumption.

For buy budget C, net input is integer C*10000/(10000+total fee bps), adjusted for ceiling-rounded fee sums. Token output uses constant-product raw integer arithmetic with the one-lamport exact-quote rounding term. Spend is net plus LP/protocol/creator/cashback fees; deposit to physical quote is net plus LP fee. For a sell, gross quote is reserve*tokens/(base+tokens); debit is gross less retained LP fee; wallet proceeds are gross less all AMM fees. Physical quote must cover debit even when virtual quote affects the marginal curve.

AMM fees are already embedded in token output and sell proceeds. CashBook separately applies submission fees. Do not subtract 2.4% again from a net return. Fee rate allocations such as protocol buyback share or routed creator holder rewards are not extra charges.

## Shared replay assumptions

Use $1/$100 when comparing the latest matched-rate policies. Ticket-size sensitivity also explored $5/$100, $5/$500, $10/$1,000, $20/$30/$40/$50 with $1,000, and proportional $20/$2,000 through $50/$5,000. Initial cash and acquisition cap are explicitly separate concepts even when equal. Maximum global pending plus open positions is 100; pending orders reserve capacity.

Buy delay proxy 0.8641496000036729 seconds and sell 0.9009818556034459 seconds came from live session 80319 successful detection-to-confirmation observations. They are fixed proxies, not calibrated total feed-to-chain latency or its tails. Historical timestamps have whole-second resolution; later transaction ordering resolves equal-second records but cannot locate our subsecond fill exactly. Feed delay was not independently calibrated. Only 6/5/5 closed trades changed recorded snapshots in the recent cost attribution, so a small observed latency effect is not proof real latency is harmless.

Barriers in the current simulation still trigger from historical swap-average marks relative to actual spent/tokens entry cost, with +20%/−10% and 300 seconds from actual modeled fill. Sale proceeds use pool reserves. That trigger-mark versus executable pool quote mismatch is separate from the original training label anchor and remains a reason upper-trigger exits can lose. The post-swap label audit did not change this existing simulator or its PnL.

Network fee assumption: 10,000 lamports per submitted transaction, successful or modeled on-chain failure. A cancelled unsent order has no invented fee. Standard ATA deposit 2,039,280 lamports per new coin is locked refundable capital, not a permanent PnL fee. Existing-account and standard ATA scenarios are distinct books, not different classifiers. Account closure/refunds were not modeled in those ATA sensitivities; do not call them realistic managed account cleanup. Deposits can reduce spendable cash and change later admissions without changing trade-return economics directly.

Historical entry-day FX converts each trade's SOL PnL; chart USD equity uses fixed initial FX of $105.07/SOL in recent runs. Daily entry FX values include $100.25/$101.95/$105.07. Do not silently compare different dollar conversion conventions.

## Liquidity investigation

The user expected graduated pools to have thousands of dollars and rightly challenged treating $5 as inevitably impactful. The saved Genesis states contradicted a universal liquidity minimum. First recorded post-transaction physical SOL-side reserves across 1,000 coins:

| Physical quote USD | Coins |
|---|---:|
| Below $10 | 207 |
| $10–100 | 204 |
| $100–1,000 | 29 |
| $1,000–5,000 | 1 |
| $5,000–10,000 | 460 |
| $10,000–20,000 | 94 |
| $20,000+ | 5 |

Median physical quote $6,767.34; minimum about $0.3519. Median total physical pool value marked at spot about $15,297.53; minimum $0.7037. Total pool value, actual quote-side cash, and virtual quote are different quantities. Thin first-swap bucket losses motivated a fixed prospective physical quote floor of $1,000 at signal and arrival. The user says acquisition starts immediately after graduation; do not casually dismiss early records as hours-late data. The actual artifact establishes first recorded transaction in the saved window; exact creation/graduation semantics require the source.

LP locking does not keep SOL-side reserves constant. Heavy selling trades tokens for SOL and can reduce physical SOL available while LP ownership remains locked. Very illiquid graduation and Mayhem mode were researched later; the conversation reached a possible Mayhem explanation. This handoff does not independently verify mode identity for each low-liquidity Genesis coin. Saved liquidity-origin audit and source evidence must be used before assigning every thin pool to that cause. Do not infer a universal linear liquidity/market-cap relation.

The unfiltered $5 equal_coin book had 211 closed trades, 143 entering below $100 physical quote, median entry depth about $6.75. First-swap total-value buckets showed equal_coin below $10: 13 wins/110 losses, −$54.12; $10–100: 203/382, −$49.75. Unnormalized: 16/125, −$56.77 and 154/340, −$49.28 respectively. Those buckets are not the actual entry quote filter. A chronological rerun is required for a prospective rule; subtracting recorded thin-pool losses does not preserve the bankroll path.

Multifaceted analysis plotted universe/entry depth, win rates, return tails, trade age, age-by-liquidity, post-entry liquidity change, sizing, and profit concentration. Original graph/source directories are retained in the ledger. These are descriptive associations on already-exposed simulations, not a newly fitted causal explanation.

## Bankroll curves and concentration

The user explicitly wanted AUM(t)=cash(t)+tokens held(t)*current token price(t), rather than spendable cash, cost-book inventory, or hypothetical liquidation proceeds. MTM curves use the latest recorded token mark. Cash near zero can mean capital invested in tokens, not insolvency. Report absolute positive-dollar AUM axes (start $1,000, fall to $483), not only signed PnL. ATA deposits are separately reported capital excluded from that requested cash-plus-token formula; missing marks stay explicit.

Large drops around hours 48 and 72 prompted a lot-level concentration audit. Around hour 48, Cfyg1eye…d5pump held 100 × $10 positions simultaneously, all stopped at one timestamp for approximately −$828.13 recorded outcome. The user correctly treated this as $1,000 exposure to one coin rather than 100 independent diversified bets. Later signals can be separate entry lots with different timers but remain correlated exposure to the same underlying coin.

Earlier profits also depended on repeated entries into successful coins, with removal of top recorded contributors capable of turning remaining dollar PnL negative. Top-coin subtraction is diagnostic sensitivity, not a strategy rerun. The user did not want arbitrary per-coin caps picked to maximize Genesis returns. They asked for conservative rules: add only to winners and avoid growth that makes buys or exits difficult.

## Current conservative admission rules

`liquidity_risk_policy.py` uses the corrected same-state sequential fill kernel, retaining all historical source and earlier outputs. One pending buy per coin. To add, every open lot must be profitable after allocating estimated aggregate sell proceeds pro rata by tokens and accounting for spend, buy and sell fees. This is more demanding than a green display mark. Next-buy fee-excluded average price impact must be <=1%; all held plus newly bought tokens must have a physically fillable aggregate sell with fee-excluded impact <=1%. Check at decision and arrival. A submitted arrival risk rejection pays its submission fee. Keep $1,000 physical quote floor and 100 global pending/open limit. No arbitrary per-coin cap or fixed cooldown is introduced.

The 1% impact budget is provisional predeclared policy, not an optimized value. At strict 0.5% development signal rate, Zeta 3 impact limits never blocked entries: pending/winner gates did the filtering. Equal_coin peak five lots/coin, unnormalized six; 76/90 successful adds. This is a conservative execution experiment, not a guaranteed payoff.

## Fair model comparison and rate sensitivity

The user rejected a comparison where Zeta 1 took ten times more trades. Fixed cutoffs were selected on common development data at equal 0.5% signal rate, not Genesis profit. At $10/$1,000 with risk rules: Zeta 1 −$53.06, equal_coin −$83.51, unnormalized −$72.54. The earlier unmatched Zeta 1 cutoff around .48562 lost about $971 and was not a fair selectivity comparison.

Latest $1/$100 existing-account books, identical rules and fixed development fractions:

| Model | Dev signal rate | Net PnL | Closed trades | Trading win rate |
|---|---:|---:|---:|---:|
| Zeta 1 | 0.5% | −$3.62 | 473 | 36.4% |
| Zeta 1 | 1% | −$22.38 | 1,355 | 40.2% |
| Zeta 1 | 2% | −$97.26 | 4,024 | 36.5% |
| Equal coin | 0.5% | −$8.10 | 361 | 35.7% |
| Equal coin | 1% | −$60.97 | 2,306 | 34.4% |
| Equal coin | 2% | −$97.21 | 4,002 | 34.3% |
| Unnormalized | 0.5% | −$7.10 | 430 | 36.5% |
| Unnormalized | 1% | −$68.07 | 2,902 | 34.1% |
| Unnormalized | 2% | −$98.56 | 3,349 | 31.8% |

All 18 books including ATA scenarios verified; original six 0.5% books reproduced. Lower thresholds did not restore profit. The 2% books nearly exhausted the bankroll, so later coin participation and trade counts reflect cash constraints. The 1% Zeta 1 conditional winner/loser returns differ from the 0.5% book; do not transfer a previous break-even rate unchanged.

At 0.5%, closed coin counts 221/182/203, no unresolved positions. Minimum MTM AUM $87.91/$89.26/$90.59 and maximum peak-to-trough MTM drawdown 21.89%/22.31%/21.82%. Initial $100 minus realized entry-day USD PnL is not identical to the fixed-FX ending chart value. Locked ATA deposits around $39–46 affect cash/AUM scenarios separately.

## Fees verified against actual fields and live receipts

`fee_field_verification_20261012_v1` locally redecoded 897 successful live swap events, made no RPC requests, and verified 897/897 quote differences equal the sum of LP/protocol/creator/cashback fee fields. Wallet fill amounts match the saved live ledger; receipt meta.fee matches network charges. Eleven missing failed/expired receipts had recorded zero fee, not missing paid successful fills. The earlier live_fee_audit helper may fetch RPC and load credentials: DO NOT execute it for a local handoff.

For a saved sell, gross 3,644,356 lamports minus net 3,600,622 equals 43,734: LP 7,289 + protocol 1,823 + creator 34,622. Buyback 911 is already inside protocol 1,823. Holder rewards 34,622 are the routed creator portion. Pool_creator_fees is accumulated balance, not another individual charge.

Genesis $1 AMM fee totals divided by total entry spend are 2.325955%/2.355718%/2.324244% for Zeta 1/equal_coin/unnormalized. Initial and later live session ratios include 2.477584% (14 closed), 2.305715% (26), 2.423426% (65), 2.253439% (107), and 2.394999% (226). These support roughly 2.3–2.4% round-trip AMM cost for the observed cohorts, not a universal Solana fee. Rates often sum to 120bps or 125bps per side and vary with historical tier. Cashback historical accrual is not immediate spendable cash; the audited live receipts had zero cashback.

At flat price and 1.2% each side, the buy/sell accounting gives cost `1-(1-.012)/(1+.012)=2.3715415%`. Actual fee total divided by entry spend depends on exit notional. Successful $1 pairs plus modeled failed submissions add roughly .24–.28% network overhead. Larger tickets spread fixed network fees across more dollars but can increase impact and change admission.

Official fee pages were previously checked: https://pump.fun/docs/fees (then updated October 8 2026), https://pump.fun/docs/terms-and-conditions, and pump-fun/pump-public-docs FEE_PROGRAM_README.md. Zero-fee app advertising meant no extra frontend commission, not no underlying protocol/LP/creator or network costs. Canonical SOL pool low-tier examples were 1.25% (creator .3%, protocol .93%, LP .02%) and 1.2% (.95%, .05%, .2%), with dynamic tiers. These are historical documentation observations; browse official sources again if answering a current fee-product question.

## Same-trade cost attribution and EV

The fixed-trade decomposition holds coins, notional, signal/entry/trigger/exit times and pre-fill states fixed. It does not rerun admissions, choose a new strategy or claim a unique causal attribution. Aggregate historical marginal spot proxy PnL was +$8.7569/+$1.3265/+$4.0468. Delay effect +$.0317/+.0397/+.0397; prior own impact +$.0252/−$.0010/+.0001; individual impact −$.2062/−$.1008/−$.1288; buy fee effect −$5.5379/−$4.2550/−$4.9914; sell fee −$5.5527/−$4.2514/−$5.0361; submission including failures −$1.1400/−$.8561/−$1.0289. Final −$3.6229/−$8.0981/−$7.0986.

Gross proxy edge per completed trade was about 1.85%/.37%/.94%, inadequate against actual fees. Buy fee effect is not necessarily identical to direct buy fee because bought quantity changes future sale value. Do not add the modeled fees again after net-return statistics.

For 0.5% $1 existing-account trades, average net winner/loser magnitudes were 28.0574/17.1786% (Zeta 1), 21.6994/15.5045% (equal), 21.1820/14.7263% (unnormalized). With failed-buy overhead separately allocated, estimated break-even win rates were 38.0569/41.7636/41.1090%; +1% per completed-ticket targets required 40.2675/44.4515/43.8938%. These estimates hold conditional payoffs/failure mix fixed; raising cutoff or changing tickets can change them. The earlier 18.98% winner/−11.59% loser illustration was from a different book and cannot be reused universally.

## Remaining interpretation limits

The label audit explains most of the 74–81% old classification versus 35–40% trading win discrepancy. Fees explain negative dollar EV for the current weak gross edge, but did not flip most old-label-positive losses. Whole-second timing, historical state resets, the mark used for triggers, missing real feed latency tails, failed exits, adverse selection, and account lifecycle remain execution limitations. Current evidence does not prove live profit, a hard downside cap, or that more tuning will cure the target. The next meaningful task is coherent label reconstruction, not another Genesis cutoff sweep.

## Historical hold times and drop attribution

These measurements belong to the superseded independent-snapshot $10/$1000 equal-coin book, not the latest conservative $1 comparison. Preserve them as the reason concentration management was investigated; they are not validated current payoffs.

| Executed holding time | Trades | Percent |
|---|---:|---:|
| <5 seconds | 183 | 7.08% |
| 5–15 seconds | 335 | 12.95% |
| 15–30 seconds | 421 | 16.28% |
| 30–60 seconds | 343 | 13.26% |
| 1–2 minutes | 828 | 32.02% |
| 2–5 minutes | 465 | 17.98% |
| 5 minutes to 5m0.9s | 11 | 0.43% |

All 2586 closed trades: median hold 60.04s, mean 72.36s, p90 154.54s. Winners median 93.04s versus losers 22.04s. These are descriptive outcomes, not a rule for entry or exit.

| Drop window hours | Peak AUM | Trough AUM | Main coin | Peak lots in coin | Coin MTM change | Realized closes |
|---|---:|---:|---|---:|---:|---:|
| [47, 50] | $1606.44 | $678.41 | Cfyg1eyeZMCC6JGNcy9V6o64VzrCFA6Krgdpe9d5pump | 100 | $-887.59 | $-828.13 |
| [70.5, 73] | $872.76 | $483.36 | 7k1Ly5r4BfD3NdeCknfF36jd5gCwB8secstUEj2cpump | 76 | $-384.48 | $-280.52 |
