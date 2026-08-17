use anyhow::Result;
use rusqlite::{Transaction, params};

use crate::decoder::{CompletionEvent, LaunchEvent, MigrationEvent, PumpEvent, TradeEventRecord};

pub(super) fn insert_pump_event(transaction: &Transaction<'_>, event: PumpEvent) -> Result<usize> {
    match event {
        PumpEvent::Launch(event) => insert_launch(transaction, event),
        PumpEvent::Trade(event) => insert_trade(transaction, event),
        PumpEvent::Completion(event) => insert_completion(transaction, event),
        PumpEvent::Migration(event) => insert_migration(transaction, event),
    }
}

fn insert_launch(transaction: &Transaction<'_>, event: LaunchEvent) -> Result<usize> {
    let context = event.context;
    Ok(transaction.execute(
        "INSERT OR IGNORE INTO launches (
            signature, log_index, slot, transaction_index, event_timestamp,
            mint, bonding_curve, user, creator, name, symbol, uri,
            virtual_token_reserves, virtual_sol_reserves, virtual_quote_reserves,
            real_token_reserves, token_total_supply, token_program, quote_mint,
            is_mayhem_mode, is_cashback_enabled
         ) VALUES (
            ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14,
            ?15, ?16, ?17, ?18, ?19, ?20, ?21
         )",
        params![
            context.signature,
            context.log_index as i64,
            context.slot as i64,
            context.transaction_index.map(|value| value as i64),
            event.timestamp,
            event.mint,
            event.bonding_curve,
            event.user,
            event.creator,
            event.name,
            event.symbol,
            event.uri,
            event.virtual_token_reserves.to_string(),
            event.virtual_sol_reserves.to_string(),
            event.virtual_quote_reserves.to_string(),
            event.real_token_reserves.to_string(),
            event.token_total_supply.to_string(),
            event.token_program,
            event.quote_mint,
            event.is_mayhem_mode,
            event.is_cashback_enabled,
        ],
    )?)
}

fn insert_trade(transaction: &Transaction<'_>, event: TradeEventRecord) -> Result<usize> {
    let context = event.context;
    let changed = transaction.execute(
        "INSERT OR IGNORE INTO trades (
            signature, log_index, slot, transaction_index, event_timestamp,
            mint, user, creator, is_buy, instruction_name, sol_amount, quote_amount,
            token_amount, virtual_sol_reserves, virtual_quote_reserves,
            virtual_token_reserves, real_sol_reserves, real_quote_reserves,
            real_token_reserves, fee_recipient, fee_basis_points, protocol_fee,
            creator_fee_basis_points, creator_fee, cashback_fee_basis_points,
            cashback, buyback_fee_basis_points, buyback_fee, quote_mint, mayhem_mode,
            track_volume, current_sol_volume, total_unclaimed_tokens,
            total_claimed_tokens, last_update_timestamp
         ) VALUES (
            ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14,
            ?15, ?16, ?17, ?18, ?19, ?20, ?21, ?22, ?23, ?24, ?25, ?26, ?27,
            ?28, ?29, ?30, ?31, ?32, ?33, ?34, ?35
         )",
        params![
            context.signature,
            context.log_index as i64,
            context.slot as i64,
            context.transaction_index.map(|value| value as i64),
            event.timestamp,
            event.mint,
            event.user,
            event.creator,
            event.is_buy,
            event.instruction_name,
            event.sol_amount.to_string(),
            event.quote_amount.to_string(),
            event.token_amount.to_string(),
            event.virtual_sol_reserves.to_string(),
            event.virtual_quote_reserves.to_string(),
            event.virtual_token_reserves.to_string(),
            event.real_sol_reserves.to_string(),
            event.real_quote_reserves.to_string(),
            event.real_token_reserves.to_string(),
            event.fee_recipient,
            event.fee_basis_points as i64,
            event.protocol_fee.to_string(),
            event.creator_fee_basis_points as i64,
            event.creator_fee.to_string(),
            event.cashback_fee_basis_points as i64,
            event.cashback.to_string(),
            event.buyback_fee_basis_points as i64,
            event.buyback_fee.to_string(),
            event.quote_mint,
            event.mayhem_mode,
            event.track_volume,
            event.current_sol_volume.to_string(),
            event.total_unclaimed_tokens.to_string(),
            event.total_claimed_tokens.to_string(),
            event.last_update_timestamp,
        ],
    )?;

    if changed == 1 {
        for shareholder in event.shareholders {
            transaction.execute(
                "INSERT OR IGNORE INTO trade_fee_shares
                 (signature, log_index, shareholder, share_basis_points)
                 VALUES (?1, ?2, ?3, ?4)",
                params![
                    context.signature,
                    context.log_index as i64,
                    shareholder.address,
                    shareholder.share_basis_points as i64,
                ],
            )?;
        }
    }
    Ok(changed)
}

fn insert_completion(transaction: &Transaction<'_>, event: CompletionEvent) -> Result<usize> {
    let context = event.context;
    Ok(transaction.execute(
        "INSERT OR IGNORE INTO completions (
            signature, log_index, slot, transaction_index, event_timestamp,
            mint, bonding_curve, user, quote_mint
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        params![
            context.signature,
            context.log_index as i64,
            context.slot as i64,
            context.transaction_index.map(|value| value as i64),
            event.timestamp,
            event.mint,
            event.bonding_curve,
            event.user,
            event.quote_mint,
        ],
    )?)
}

fn insert_migration(transaction: &Transaction<'_>, event: MigrationEvent) -> Result<usize> {
    let context = event.context;
    Ok(transaction.execute(
        "INSERT OR IGNORE INTO migrations (
            signature, log_index, slot, transaction_index, event_timestamp,
            mint, bonding_curve, pool, user, mint_amount, sol_amount,
            pool_migration_fee, quote_mint
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
        params![
            context.signature,
            context.log_index as i64,
            context.slot as i64,
            context.transaction_index.map(|value| value as i64),
            event.timestamp,
            event.mint,
            event.bonding_curve,
            event.pool,
            event.user,
            event.mint_amount.to_string(),
            event.sol_amount.to_string(),
            event.pool_migration_fee.to_string(),
            event.quote_mint,
        ],
    )?)
}
