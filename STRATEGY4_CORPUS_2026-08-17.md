# Strategy 4 optimization corpus — 2026-08-17

> Subsequent experiment: live run 20 replaces the $5 probe below with a $0
> virtual probe; the first funded stage is $50. The table remains the historical
> evidence used to select the throttle rules and has not been relabeled.

CATE is excluded because its high-cap, multi-day stair-step regime needs a separate model.
All replays used local transaction caches and consumed zero new Helius credits. Each window starts with an independent $500 balance; balances are not compounded between windows.

## Regression found

The pullback-and-reclaim throttle rule converted TOAD from a large winner into an $85 loss. After the position reached $100, the rule waited for a pullback and then bought the reclaimed high. One second of TOAD price movement raised the final fill by about 18%, after which ordinary volatility tripped the loss cap.

The replay command also silently forced a 30-second probe confirmation instead of honoring the live configuration. That override was removed.

## Selected configuration

- $5 probe.
- Ten seconds of sustained probe qualification before $50.
- Fresh flow and at least +10% weighted return before $100.
- Portfolio throttle requires at least +20% weighted return.
- Final throttle requires, within the newest 30 seconds: at least 100 buy transactions, 50 distinct traders, and 25 net buyers in exact historical data.
- In live compact-stream mode, exact buy-transaction velocity is combined with stricter Jupiter five-minute breadth floors of 100 traders and 50 net buyers.
- Final throttle must occur within 120 seconds of reaching $100. A later burst is a new campaign and cannot inherit the old throttle state.
- Pullback-and-reclaim is disabled. It caused late breakout chasing.
- Existing volume-led exits and staged profit management remain intact.

## Optimized runner windows

| Window | Gross deployed | Realized P&L | Largest position |
|---|---:|---:|---:|
| PLANSEM | $205.00 | +$66.12 | $100.00 |
| K-HOME | $715.00 | +$609.83 | $500.00 |
| BILLY | $125.00 | +$51.05 | $100.00 |
| LAYOOO A | $165.00 | +$8.20 | $100.00 |
| LAYOOO B | $105.00 | +$11.17 | $100.00 |
| TOAD A | $518.07 | +$2,240.16 | $463.07 |
| TOAD B | $110.00 | -$10.41 | $100.00 |
| TOAD C | $65.00 | -$7.30 | $50.00 |
| GUNICORN | $428.73 | +$790.18 | $423.73 |
| CRASHIUS | $5.00 | +$0.81 | $5.00 |
| RADON | $15.00 | +$11.34 | $5.00 |

Aggregate across independent windows: 38 trades, 31 closed, 16 winners, 15 losses, $2,456.80 gross deployed, and +$3,771.16 realized P&L.

TOAD combined: +$2,222.45. The prior current-strategy result was about -$86.

## Portfolio-throttle trades

Only three positions exceeded $100:

| Coin | Final size | Net return | P&L |
|---|---:|---:|---:|
| K-HOME | $500.00 | +121.91% | +$609.57 |
| TOAD | $463.07 | +485.60% | +$2,248.67 |
| GUNICORN | $423.73 | +186.48% | +$790.18 |

Full-throttle result: 3 wins, 0 losses, +$3,648.43. The worst complete replay window was -$10.41.

## Controls

The available ordinary/control windows produced three closed $5 probes for -$2.28 combined. No control reached full size. The control sample is still too small to prove out-of-sample edge.

## Learned rule

Five-minute volume and buyer totals describe accumulated attention; they do not prove it is replenishing now. The portfolio throttle must be earned by fresh transaction velocity and broad participation immediately after the $100 stage. A late threshold crossing is not confirmation—it is often the exact moment we get hoodwinked into buying a local top.

## Caveat

The runner set is intentionally selected and profit is concentrated in three outliers. These results validate the repaired mechanics, not production edge. The next live paper run must measure false-throttle frequency and maximum paper-wallet drawdown without changing these rules mid-run.
