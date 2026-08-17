# Wallet watcher

This is an independent, read-only Strategy 1 research collector. It subscribes to
successful transactions involving the configured wallets, including transactions
that change an associated token-account balance. It does not submit trades and does
not alter the main `kill-trenches` collector or database.

## What it records

- Full Helius transaction notification, compressed losslessly in SQLite.
- Slot, transaction index, observation time, fee, compute usage and invoked programs.
- Every watched wallet matched by a transaction.
- Native SOL, wrapped SOL, combined quote-asset flow, and SPL-token changes.
- A conservative buy/sell inference when exactly one non-native token changes in
  the opposite direction from SOL.
- Session positions and realized P&L when the complete cost basis is known.

P&L is deliberately marked unknown when the watcher first observes an existing
position, when multiple non-native tokens change, or when SOL/token flows do not
look like a simple exchange. The raw transaction remains available for later
forensic decoding. P&L combines native SOL and wrapped SOL so wrapping operations
cancel rather than appearing as profit or loss. The resulting quote flow retains
fees, priority fees, tips and rent paid or returned by the watched wallet, which is
appropriate for cash P&L but may require additional attribution for complex
transactions.

## Run

From the repository root:

```sh
cargo run --release --manifest-path watcher/Cargo.toml
```

The process reads `SOLANA_WSS_URL` from the repository `.env`, wallets from
`watcher/wallets.txt`, and writes `data/watcher.sqlite` by default.

Optional environment variables:

```text
WATCHER_DB_PATH=/absolute/path/to/watcher.sqlite
WATCHER_WALLETS_FILE=/absolute/path/to/wallets.txt
WATCHER_COMMITMENT=confirmed
WATCHER_CHANNEL_CAPACITY=10000
```

## P&L queries

Known realized session P&L by wallet:

```sql
SELECT wallet,
       SUM(CAST(realized_pnl_lamports AS INTEGER)) / 1000000000.0 AS realized_sol
FROM pnl_events
WHERE basis_known = 1 AND realized_pnl_lamports IS NOT NULL
GROUP BY wallet;
```

Current inferred positions:

```sql
SELECT wallet, mint, quantity_raw, remaining_cost_lamports,
       cumulative_realized_lamports, basis_known
FROM positions
ORDER BY updated_at_ms DESC;
```
