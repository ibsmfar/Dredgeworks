# Strategy 4 long-entry flowchart

Paste the Mermaid block into <https://mermaid.live/> to view/edit it.

```mermaid
flowchart TD
    A[Jupiter trending pulse<br/>every 30s] --> B{Token in universe?}

    B -->|No| BX[Ignore]
    B -->|Yes| C{Discovery volume gate}

    B -. requires .-> B1[MCAP > 0<br/>MCAP <= $10M<br/>5m buy vol / MCAP >= 0.5%]

    C -->|No| CX[Keep observing only]
    C -->|Yes| D{Fresh activity?}

    C -. normal path .-> C1[5m buy volume >= min buy threshold<br/>buy share >= 55%]
    C -. turnover exception .-> C2[Top 10 ranked<br/>buy share >= 50%<br/>buy vol >= 2x min buy<br/>buy vol / MCAP >= 1.5%<br/>5m price change >= 10%]
    C -. min buy threshold .-> C3[max $5k, min 5% liquidity, $20k]

    D -->|No cached/stale sample| DX[Do not count this pulse]
    D -->|Yes| E{3 qualifying pulses<br/>inside last 4 decisions?}
    D -. fresh means .-> D1[first seen OR buy count increased OR buy vol increased by >= $250]

    E -->|No| EX[Keep pulsing]
    E -->|Yes| F[Promote candidate<br/>start Helius exact pool watch<br/>warm HA from prior 30m when available]

    F --> G{Candidate entry gate}

    G -->|No| GX[Keep investigating until timeout<br/>then expire]
    G -->|Yes| H[Open virtual probe<br/>no funded position yet]

    G -. basic market gates .-> G1[Entry MCAP between $150k and $10M<br/>liquidity >= $0]
    G -. exact flow window .-> G2[45s Helius flow window<br/>buy volume >= min buy threshold<br/>buy share >= 50%<br/>buys in >= 3 active 15s buckets<br/>largest buy/batch <= 40%<br/>price return >= 2%]
    G -. rebound penalty .-> G3[If candidate fell >= 15% from candidate high:<br/>needs fresh 30s rebound flow<br/>buy share >= 55%<br/>price +2%]

    H --> I{First funded entry gate<br/>Stage 0 -> Stage 1}

    I -->|No| H
    I -->|Yes| J[Fund Stage 1<br/>target total $20]

    I -. must pass .-> I1[Virtual probe return >= +15%<br/>virtual probe age >= 30s<br/>virtual probe runup <= +75%<br/>5m buy share >= 51.5%<br/>flow not exhausted<br/>fresh 30s scale gate passes]

    J --> K{Stage 2 gate}
    K -->|No| P[Hold/manage open position]
    K -->|Yes| L[Scale to $50 total]

    K -. must pass .-> K1[Fresh 30s flow gate<br/>buy share >= 52%<br/>prorated buy volume threshold<br/>>= 2 active buckets<br/>largest buy/batch <= 40%<br/>fresh price +2%<br/>price +2% since last scale<br/>weighted return >= +10%<br/>breadth >= 25 buys, 25 traders, 13 net buyers]

    L --> M{Stage 3 gate}
    M -->|No| P
    M -->|Yes| N[Scale to $100 total]

    M -. must pass .-> M1[Same fresh 30s gate<br/>weighted return >= +10%<br/>breadth >= 50 buys, 50 traders, 25 net buyers]

    N --> O{Stage 4 final throttle gate}
    O -->|No| P
    O -->|Yes| Q[Deploy remaining available cash]

    O -. must pass .-> O1[Fresh 30s gate<br/>weighted return >= +20%<br/>stage is fresh: within 120s of prior scale<br/>>= 100 fresh buy transactions<br/>fresh/reported breadth:<br/>50 traders, 25 net buyers if exact available<br/>or 100 traders, 50 net buyers live compact fallback]

    Q --> P

    P --> R{Exit / risk management}
    R -->|5m HA closes red| R1[Exit funded trade<br/>reason: heikin_ashi_5m_red_close]
    R -->|Cost-basis danger| R2[Exit early<br/>reason: heikin_ashi_cost_basis_guard]
    R -->|Profit-protection danger| R3[Exit early<br/>reason: heikin_ashi_projected_5m_red_guard]
    R -->|Negative-flow catalyst| R4[Exit<br/>sell share >= 53%<br/>net sells >= max $2k, 5% liquidity<br/>>= 2 active 5s buckets<br/>persists 30s]
    R -->|Max hold| R5[Exit after 3h]
    R -->|No exit| P

    R2 -. definition .-> R2A[Scaled position<br/>projected 5m HA would turn red after -7.5% drift<br/>projected return near/below mcap bucket floor<br/>AND 2 red 1m HA candles OR weak flow]
    R3 -. definition .-> R3A[Peak return >= +20%<br/>projected 5m HA would turn red after -7.5% drift<br/>projected return <= bucket floor<br/>bucket floor: small/mid 0%, large +10%]

    GX --> Z[Stop Helius watch for expired candidate]
    R1 --> Z2[20m HA re-entry cooldown currently applies]
    R2 --> Z2
    R3 --> Z2
    R4 --> Z2
```

