# Strategy 3: attention-wallet copytrade replay

## Scope

- Fixed history window: 2026-08-05 18:20:58 UTC through 2026-08-12 18:20:58 UTC.
- Nineteen Solana wallets; Base addresses were excluded entirely.
- No coin-age, market-cap, launchpad, or token-selection filter was applied to wallet buys.
- Helius credit baseline supplied before ingestion: 241,376.
- Candidate paper sizes: 0.5 SOL, 1.0 SOL, and 1.5 SOL.

## Credit-controlled collection

The first pass used `getTransactionsForAddress` with full transaction details, successful
transactions only, related token accounts whose balance changed, and a server-side seven-day
block-time filter. Pages were capped at 1,000 transactions and compressed before indexing.

- 36 wallet-history calls (approximately 1,800 credits).
- 24,469 wallet-linked records.
- 24,042 unique transactions.
- 1,857 preliminary buys spanning 504 mints.
- 1,854 were simple one-token buys; three were complex transactions.

An initial pool-window collector was stopped after a hyperactive pool returned 38,797
transactions in eleven minutes. That experiment used 51 completed calls before interruption. It was replaced
with a bounded collector that starts at the source trade's exact `slot:transactionIndex` cursor
and retrieves at most the next 100 successful pool transactions.

- 1,299 signals had an unambiguous token vault, quote vault, and pre-trade reserves.
- 558 signals remain preserved but were not assigned invented liquidity or prices.
- 1,299 bounded tape calls (approximately 64,950 credits).
- 124,893 post-signal pool transactions.
- Expected total usage after the supplied baseline is approximately 69,350 credits: 1,386
  persisted calls plus one cursor-validation call, at 50 credits each.

All paid responses are cached locally. Rerunning analysis costs no Helius credits.

## Replay model

The first size-aware replay is restricted to PumpSwap signals. Other pool types are retained
but deferred because constant-product reserve math is not valid for concentrated-liquidity and
bin-based pools.

- 1,012 PumpSwap signals produced usable post-signal swap states.
- 257 non-PumpSwap signals were deferred.
- 30 PumpSwap signals had no subsequent usable swap state in the bounded tape.
- Hourly SOL/USD conversion came from Coinbase SOL-USD candles.
- The source trade's effective fee was estimated from gross wallet quote spend versus quote
  tokens deposited into the pool.
- Entry and exit impact were calculated against the actual contemporaneous reserves.
- A fixed 0.002 SOL round-trip network/tip cost was charged.
- A hard stop was allowed to gap through -8%; fills were not granted at an unavailable stop
  price.

Historical transaction data does not reveal whether our local observation happened exactly
200 ms or 500 ms after a trade. Three execution models were therefore kept distinct:

1. `next_event`: immediately before the next pool event (optimistic and not treated as practical).
2. `next_slot`: first available pool state in a later slot.
3. `one_second`: first available pool state at least one second after the source buy.

Four exits were tested, rather than searching thousands of arbitrary combinations:

- +10% take-profit, -8% hard stop, 30-second timeout.
- +15% take-profit, -8% hard stop, 60-second timeout.
- +10% trailing-stop activation, 10% trail, -8% hard stop, 120-second timeout.
- Source-wallet sell, -8% hard stop, 300-second timeout.

## The important correction: repeated buys are not independent signals

Treating every repeated buy as a fresh trade produced misleading results. The practical analysis
collapses buys of the same mint by the same wallet inside ten minutes into one attention episode.
This reduced 1,012 raw replayed signals to 576 episodes. This is both statistically cleaner and
closer to what a live strategy would do: it prevents repeatedly piling into the same campaign.

## Headline result

For the simple +15% / -8% / 60-second exit at 0.5 SOL:

| Wallet | Entry | Episodes | Win rate | Total P&L | Mean return |
|---|---:|---:|---:|---:|---:|
| runitbackghost | next slot | 103 | 49.5% | +1.642 SOL | +3.19% |
| runitbackghost | one second | 99 | 49.5% | +1.269 SOL | +2.56% |
| remusofmars | next slot | 80 | 52.5% | +0.980 SOL | +2.45% |
| remusofmars | one second | 78 | 47.4% | +0.204 SOL | +0.52% |
| pow | next slot | 39 | 35.9% | -0.223 SOL | -1.15% |
| pow | one second | 36 | 25.0% | -0.123 SOL | -0.68% |
| frankdegod | next slot | 44 | 54.5% | +0.921 SOL | +4.19% |
| frankdegod | one second | 40 | 52.5% | +0.449 SOL | +2.25% |

Known attention is not enough by itself. Pow attracted attention but was negative after entry
latency and execution costs. Runitbackghost was the strongest repeatable source. Remus lost most
of its edge under a one-second delay. Frankdegod is interesting but has a small holdout sample.

## Chronological holdout

The final 30% of episodes was not used to select the headline exit. At 0.5 SOL with the
+15% / -8% / 60-second exit:

| Wallet | Entry | Train trades / P&L | Holdout trades / P&L |
|---|---:|---:|---:|
| runitbackghost | next slot | 75 / +0.761 SOL | 29 / +0.852 SOL |
| runitbackghost | one second | 73 / +0.210 SOL | 26 / +1.059 SOL |
| remusofmars | next slot | 62 / +0.828 SOL | 18 / +0.151 SOL |
| remusofmars | one second | 60 / +0.238 SOL | 18 / -0.035 SOL |
| pow | next slot | 23 / -0.076 SOL | 16 / -0.147 SOL |
| pow | one second | 23 / +0.010 SOL | 13 / -0.133 SOL |
| frankdegod | next slot | 36 / +0.821 SOL | 8 / +0.101 SOL |
| frankdegod | one second | 33 / +0.557 SOL | 7 / -0.108 SOL |

Runitbackghost is the only wallet in this small first sample that is positive in every relevant
train/holdout and latency cell.

## Position-size effect

Using runitbackghost episodes with the +15% / -8% / 60-second exit:

| Entry | Size | Trades | Total P&L | Mean return | Median entry impact |
|---|---:|---:|---:|---:|---:|
| next slot | 0.5 SOL | 103 | +1.626 SOL | +3.16% | 1.32% |
| next slot | 1.0 SOL | 103 | +2.989 SOL | +2.90% | 1.65% |
| next slot | 1.5 SOL | 103 | +2.848 SOL | +1.84% | 1.97% |
| one second | 0.5 SOL | 99 | +1.269 SOL | +2.56% | 1.33% |
| one second | 1.0 SOL | 99 | +1.932 SOL | +1.95% | 1.67% |
| one second | 1.5 SOL | 99 | +2.001 SOL | +1.35% | 1.99% |

The first sample suggests 1.0 SOL may maximize absolute expected profit better than 1.5 SOL.
The larger size still makes money historically, but additional impact consumes too much of the
percentage edge. This needs live quote validation before any capital is used.

## Source-size clue

Runitbackghost's median episode buy was roughly 13 SOL-equivalent. Five observed buys below
0.25 SOL-equivalent lost money as a group, while buys above 1 SOL-equivalent were substantially
better. This is a useful paper-trading variant, not yet a production filter, because the buckets
were discovered in-sample.

## What this does and does not establish

It establishes a plausible, measurable hypothesis:

> The first substantial runitbackghost buy in a wallet/mint attention episode may leave enough
> follower flow for a 0.5-1.0 SOL copy entered in the next slot or approximately one second later.

It does not establish live profitability. Remaining risks include precise routing fees, dynamic
PumpSwap fee changes, transactions that land between our observation and execution, failed sends,
sell inclusion latency, adverse selection in the wallets' future behavior, and the possibility
that seven days captured an unusually favorable regime.

## Frozen live-paper variants

The first live-paper run should record all signals but make no real trades. It should compare:

1. Runitbackghost, first wallet/mint episode after a ten-minute cooldown, no source-size filter.
2. The same rule with a source buy of at least 1 SOL-equivalent.
3. Remus and Frankdegod as separate experimental arms, never pooled with runitbackghost.
4. Pow as a negative/control arm.

Each arm should simulate 0.5, 1.0, and 1.5 SOL with actual observed signal latency, quote latency,
entry impact, send latency, +15% take-profit, -8% hard stop, and a 60-second timeout. Parameters
must remain frozen during the initial paper period.

## Artifacts

- `data/strategy3_wallet_history_7d.sqlite`: indexed history and replay tapes.
- `data/strategy3_wallet_history_cache`: compressed wallet-history API pages.
- `data/strategy3_signal_tape_cache`: compressed bounded post-signal pages.
- `analysis/artifacts/strategy3_copytrade_7d/outcomes.csv`: every simulated outcome.
- `analysis/artifacts/strategy3_copytrade_7d/episode_wallet_summary.csv`: wallet-level results.
- `analysis/artifacts/strategy3_copytrade_7d/episode_holdout_summary.csv`: chronological split.
