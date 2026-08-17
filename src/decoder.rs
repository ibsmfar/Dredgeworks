//! Converts Anchor events embedded in Pump transaction logs into stable,
//! analysis-friendly records. Raw notifications remain the source of truth.

use anchor_lang::{AnchorDeserialize, Discriminator};
use anyhow::{Context, Result, anyhow};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use pump_rust_client::pump::events::{
    CompleteEvent, CompletePumpAmmMigrationEvent, CreateEvent, TradeEvent,
};
use serde_json::Value;

use crate::model::RawTransaction;

#[cfg(test)]
pub const REAL_TRADE_EVENT_FIXTURE: &str = "vdt/007mYe54wXc7fBAKs0tQxkMXHPrYq67xL7OXnEzYCmkOCJ2db677MwAAAAAAaB3A25UDAAAAootf0mq0eaapzGy/awsj62GIWjceASCsqRO+7z0TinijTnlqAAAAANO3eiwAAAAAT0AXY+IoAwBo3vwFAAAAAE+oBBdRKgIA6JMUH7GOnxV02BDheOGeMGBOMXWqLkoy38hgByfRBwkAAAAAAAAAAAAAAAAAAAAA1O6d5NinQ3GHe6u6zm5o4VZNi6LW61kqHeyCIKJeE00AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAAAHNlbGwBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACu+zMAAAAAANO3eiwAAAAAaN78BQAAAAA=";

#[cfg(test)]
pub const REAL_CREATE_EVENT_FIXTURE: &str = "G3KpTd7rY3YRAAAAUFVNUCBNRSBBR0FJTiBQTFMEAAAAUFVNUEMAAABodHRwczovL2lwZnMuaW8vaXBmcy9RbWVMY0RhejU2dUVSdEM3UlFrQURuTFh4eEdLclVzNTRTUmV1Y0NhU1BHM0JB3PruhtQxJAtJYhCQHr1E+7vP0zL+rJN08uFRlxo753+dzTtxa3vOyzVHku8Fe8V9y+CLmDxFPRGBuebZ6j4rxDtKN4rKBEJu7YDGTDiVdpOSxp1o2tDxTqATjvSQ9keGO0o3isoEQm7tgMZMOJV2k5LGnWja0PFOoBOO9JD2R4a8AkxqAAAAAAAQ2EfjzwMAAKwj/AYAAAAAeMX7UdECAACAxqR+jQMABt324e51j94YQl285GzN2rYa/E2DuQ0n/r35KNihi/wBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAKwj/AYAAAA=";

#[derive(Debug, Default)]
pub struct DecodeOutcome {
    pub events: Vec<PumpEvent>,
    pub warnings: Vec<DecodeWarning>,
}

#[derive(Debug)]
pub struct DecodeWarning {
    pub log_index: usize,
    pub reason: String,
}

#[derive(Debug)]
pub enum PumpEvent {
    Launch(LaunchEvent),
    Trade(TradeEventRecord),
    Completion(CompletionEvent),
    Migration(MigrationEvent),
}

#[derive(Debug)]
pub struct EventContext {
    pub signature: String,
    pub slot: u64,
    pub transaction_index: Option<u64>,
    pub log_index: usize,
}

#[derive(Debug)]
pub struct LaunchEvent {
    pub context: EventContext,
    pub timestamp: i64,
    pub mint: String,
    pub bonding_curve: String,
    pub user: String,
    pub creator: String,
    pub name: String,
    pub symbol: String,
    pub uri: String,
    pub virtual_token_reserves: u64,
    pub virtual_sol_reserves: u64,
    pub virtual_quote_reserves: u64,
    pub real_token_reserves: u64,
    pub token_total_supply: u64,
    pub token_program: String,
    pub quote_mint: String,
    pub is_mayhem_mode: bool,
    pub is_cashback_enabled: bool,
}

#[derive(Debug)]
pub struct TradeEventRecord {
    pub context: EventContext,
    pub timestamp: i64,
    pub mint: String,
    pub user: String,
    pub creator: String,
    pub is_buy: bool,
    pub instruction_name: String,
    pub sol_amount: u64,
    pub quote_amount: u64,
    pub token_amount: u64,
    pub virtual_sol_reserves: u64,
    pub virtual_quote_reserves: u64,
    pub virtual_token_reserves: u64,
    pub real_sol_reserves: u64,
    pub real_quote_reserves: u64,
    pub real_token_reserves: u64,
    pub fee_recipient: String,
    pub fee_basis_points: u64,
    pub protocol_fee: u64,
    pub creator_fee_basis_points: u64,
    pub creator_fee: u64,
    pub cashback_fee_basis_points: u64,
    pub cashback: u64,
    pub buyback_fee_basis_points: u64,
    pub buyback_fee: u64,
    pub quote_mint: String,
    pub mayhem_mode: bool,
    pub track_volume: bool,
    pub current_sol_volume: u64,
    pub total_unclaimed_tokens: u64,
    pub total_claimed_tokens: u64,
    pub last_update_timestamp: i64,
    pub shareholders: Vec<FeeShare>,
}

#[derive(Debug)]
pub struct FeeShare {
    pub address: String,
    pub share_basis_points: u16,
}

#[derive(Debug)]
pub struct CompletionEvent {
    pub context: EventContext,
    pub timestamp: i64,
    pub mint: String,
    pub bonding_curve: String,
    pub user: String,
    pub quote_mint: String,
}

#[derive(Debug)]
pub struct MigrationEvent {
    pub context: EventContext,
    pub timestamp: i64,
    pub mint: String,
    pub bonding_curve: String,
    pub pool: String,
    pub user: String,
    pub mint_amount: u64,
    pub sol_amount: u64,
    pub pool_migration_fee: u64,
    pub quote_mint: String,
}

pub fn decode_notification(transaction: &RawTransaction) -> Result<DecodeOutcome> {
    let notification: Value = serde_json::from_slice(&transaction.payload)
        .context("stored transaction notification is not valid JSON")?;
    let logs = notification
        .pointer("/params/result/transaction/meta/logMessages")
        .or_else(|| notification.pointer("/params/result/value/logs"))
        .and_then(Value::as_array)
        .context("notification has neither transaction logs nor standard logs")?;

    let mut outcome = DecodeOutcome::default();
    for (log_index, value) in logs.iter().enumerate() {
        let Some(encoded_fields) = value
            .as_str()
            .and_then(|line| line.strip_prefix("Program data: "))
        else {
            continue;
        };

        // Solana's sol_log_data may emit multiple independently encoded fields
        // on one line, separated by spaces.
        for encoded in encoded_fields.split_whitespace() {
            let bytes = match STANDARD.decode(encoded) {
                Ok(bytes) => bytes,
                Err(error) => {
                    outcome.warnings.push(DecodeWarning {
                        log_index,
                        reason: format!("invalid base64 event payload: {error}"),
                    });
                    continue;
                }
            };

            match decode_event(transaction, log_index, &bytes) {
                Ok(Some(event)) => outcome.events.push(event),
                Ok(None) => {}
                Err(error) => outcome.warnings.push(DecodeWarning {
                    log_index,
                    reason: error.to_string(),
                }),
            }
        }
    }

    Ok(outcome)
}

fn decode_event(
    transaction: &RawTransaction,
    log_index: usize,
    bytes: &[u8],
) -> Result<Option<PumpEvent>> {
    if bytes.starts_with(CreateEvent::DISCRIMINATOR) {
        let event = deserialize_event::<CreateEvent>(bytes)?;
        return Ok(Some(PumpEvent::Launch(LaunchEvent {
            context: context(transaction, log_index),
            timestamp: event.timestamp,
            mint: event.mint.to_string(),
            bonding_curve: event.bonding_curve.to_string(),
            user: event.user.to_string(),
            creator: event.creator.to_string(),
            name: event.name,
            symbol: event.symbol,
            uri: event.uri,
            virtual_token_reserves: event.virtual_token_reserves,
            virtual_sol_reserves: event.virtual_sol_reserves,
            virtual_quote_reserves: event.virtual_quote_reserves,
            real_token_reserves: event.real_token_reserves,
            token_total_supply: event.token_total_supply,
            token_program: event.token_program.to_string(),
            quote_mint: event.quote_mint.to_string(),
            is_mayhem_mode: event.is_mayhem_mode,
            is_cashback_enabled: event.is_cashback_enabled,
        })));
    }

    if bytes.starts_with(TradeEvent::DISCRIMINATOR) {
        let event = deserialize_event::<TradeEvent>(bytes)?;
        return Ok(Some(PumpEvent::Trade(TradeEventRecord {
            context: context(transaction, log_index),
            timestamp: event.timestamp,
            mint: event.mint.to_string(),
            user: event.user.to_string(),
            creator: event.creator.to_string(),
            is_buy: event.is_buy,
            instruction_name: event.ix_name,
            sol_amount: event.sol_amount,
            quote_amount: event.quote_amount,
            token_amount: event.token_amount,
            virtual_sol_reserves: event.virtual_sol_reserves,
            virtual_quote_reserves: event.virtual_quote_reserves,
            virtual_token_reserves: event.virtual_token_reserves,
            real_sol_reserves: event.real_sol_reserves,
            real_quote_reserves: event.real_quote_reserves,
            real_token_reserves: event.real_token_reserves,
            fee_recipient: event.fee_recipient.to_string(),
            fee_basis_points: event.fee_basis_points,
            protocol_fee: event.fee,
            creator_fee_basis_points: event.creator_fee_basis_points,
            creator_fee: event.creator_fee,
            cashback_fee_basis_points: event.cashback_fee_basis_points,
            cashback: event.cashback,
            buyback_fee_basis_points: event.buyback_fee_basis_points,
            buyback_fee: event.buyback_fee,
            quote_mint: event.quote_mint.to_string(),
            mayhem_mode: event.mayhem_mode,
            track_volume: event.track_volume,
            current_sol_volume: event.current_sol_volume,
            total_unclaimed_tokens: event.total_unclaimed_tokens,
            total_claimed_tokens: event.total_claimed_tokens,
            last_update_timestamp: event.last_update_timestamp,
            shareholders: event
                .shareholders
                .into_iter()
                .map(|shareholder| FeeShare {
                    address: shareholder.address.to_string(),
                    share_basis_points: shareholder.share_bps,
                })
                .collect(),
        })));
    }

    if bytes.starts_with(CompleteEvent::DISCRIMINATOR) {
        let event = deserialize_event::<CompleteEvent>(bytes)?;
        return Ok(Some(PumpEvent::Completion(CompletionEvent {
            context: context(transaction, log_index),
            timestamp: event.timestamp,
            mint: event.mint.to_string(),
            bonding_curve: event.bonding_curve.to_string(),
            user: event.user.to_string(),
            quote_mint: event.quote_mint.to_string(),
        })));
    }

    if bytes.starts_with(CompletePumpAmmMigrationEvent::DISCRIMINATOR) {
        let event = deserialize_event::<CompletePumpAmmMigrationEvent>(bytes)?;
        return Ok(Some(PumpEvent::Migration(MigrationEvent {
            context: context(transaction, log_index),
            timestamp: event.timestamp,
            mint: event.mint.to_string(),
            bonding_curve: event.bonding_curve.to_string(),
            pool: event.pool.to_string(),
            user: event.user.to_string(),
            mint_amount: event.mint_amount,
            sol_amount: event.sol_amount,
            pool_migration_fee: event.pool_migration_fee,
            quote_mint: event.quote_mint.to_string(),
        })));
    }

    Ok(None)
}

fn deserialize_event<T>(bytes: &[u8]) -> Result<T>
where
    T: AnchorDeserialize + Discriminator,
{
    let mut data = bytes
        .strip_prefix(T::DISCRIMINATOR)
        .ok_or_else(|| anyhow!("event discriminator mismatch"))?;
    T::deserialize(&mut data).context("recognized Pump event could not be decoded")
}

fn context(transaction: &RawTransaction, log_index: usize) -> EventContext {
    EventContext {
        signature: transaction.signature.clone(),
        slot: transaction.slot,
        transaction_index: transaction.transaction_index,
        log_index,
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::{
        PumpEvent, REAL_CREATE_EVENT_FIXTURE, REAL_TRADE_EVENT_FIXTURE, decode_notification,
    };
    use crate::model::{RawPayloadKind, RawTransaction};

    #[test]
    fn decodes_real_mainnet_trade_event() {
        let payload = json!({
            "params": {"result": {"transaction": {"meta": {"logMessages": [
                "Program log: Instruction: SellV2",
                format!("Program data: {REAL_TRADE_EVENT_FIXTURE}"),
                "Program 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P success"
            ]}}}}
        })
        .to_string()
        .into_bytes();
        let transaction = RawTransaction {
            signature: "5QCwVQJPGszgideu1nGf9safw7WpYTEBY4pUHUwCV7vMknfww9E8YbcLeCp1mxbehSAmAyi7t6nyDzoS4Rnmf7XU".to_owned(),
            slot: 438_330_512,
            transaction_index: None,
            observed_at_ms: 0,
            payload,
            payload_kind: RawPayloadKind::FullTransaction,
            subscription_id: 1,
            subscription_target: None,
        };

        let outcome = decode_notification(&transaction).unwrap();
        assert!(outcome.warnings.is_empty());
        assert_eq!(outcome.events.len(), 1);
        let PumpEvent::Trade(trade) = &outcome.events[0] else {
            panic!("expected a trade event")
        };
        assert!(!trade.is_buy);
        assert_eq!(trade.instruction_name, "sell");
        assert_eq!(trade.mint, "98P2VsJvo9KUx6sW1LeZotTTn2ANhev9gNksSoZjpump");
        assert_eq!(trade.sol_amount, 3_406_766);
        assert_eq!(trade.token_amount, 3_942_171_811_176);
        assert_eq!(trade.context.log_index, 1);
        assert_eq!(trade.context.slot, 438_330_512);
    }

    #[test]
    fn decodes_real_mainnet_create_event() {
        let payload = json!({
            "params": {"result": {"transaction": {"meta": {"logMessages": [
                format!("Program data: {REAL_CREATE_EVENT_FIXTURE}")
            ]}}}}
        })
        .to_string()
        .into_bytes();
        let transaction = RawTransaction {
            signature: "5UKf1Fgb5eZeEa85rfHVCYDDFFmJKbxNn3NU84YPXY1AkdaYd29Sz3mrSCmA5inmkYsiwyGKbfZn4Ti7dBhbn4Np".to_owned(),
            slot: 431_225_801,
            transaction_index: None,
            observed_at_ms: 0,
            payload,
            payload_kind: RawPayloadKind::FullTransaction,
            subscription_id: 1,
            subscription_target: None,
        };

        let outcome = decode_notification(&transaction).unwrap();
        assert!(outcome.warnings.is_empty());
        assert_eq!(outcome.events.len(), 1);
        let PumpEvent::Launch(launch) = &outcome.events[0] else {
            panic!("expected a launch event")
        };
        assert_eq!(launch.name, "PUMP ME AGAIN PLS");
        assert_eq!(launch.symbol, "PUMP");
        assert_eq!(launch.mint, "FsccthAhVcuKViTQPFg8Rfqpk4WMoxPxnP3fzwYvpump");
        assert_eq!(launch.context.slot, 431_225_801);
    }

    #[test]
    fn decodes_trade_from_free_standard_logs_format() {
        let payload = json!({
            "params": {"result": {
                "context": {"slot": 438330512},
                "value": {
                    "signature": "free-mode-trade",
                    "err": null,
                    "logs": [format!("Program data: {REAL_TRADE_EVENT_FIXTURE}")]
                }
            }}
        })
        .to_string()
        .into_bytes();
        let transaction = RawTransaction {
            signature: "free-mode-trade".to_owned(),
            slot: 438_330_512,
            transaction_index: None,
            observed_at_ms: 0,
            payload,
            payload_kind: RawPayloadKind::LogsOnly,
            subscription_id: 1,
            subscription_target: None,
        };

        let outcome = decode_notification(&transaction).unwrap();
        assert_eq!(outcome.events.len(), 1);
        assert!(matches!(&outcome.events[0], PumpEvent::Trade(trade) if !trade.is_buy));
    }

    #[test]
    fn ignores_other_program_events_without_guessing() {
        let payload = json!({
            "params": {"result": {"transaction": {"meta": {"logMessages": [
                "Program data: AAAAAAAAAAAAAAAAAAAAAA=="
            ]}}}}
        })
        .to_string()
        .into_bytes();
        let transaction = RawTransaction {
            signature: "unrelated".to_owned(),
            slot: 1,
            transaction_index: None,
            observed_at_ms: 0,
            payload,
            payload_kind: RawPayloadKind::FullTransaction,
            subscription_id: 1,
            subscription_target: None,
        };

        let outcome = decode_notification(&transaction).unwrap();
        assert!(outcome.events.is_empty());
        assert!(outcome.warnings.is_empty());
    }

    #[test]
    fn accepts_multiple_sol_log_data_fields() {
        let payload = json!({
            "params": {"result": {"transaction": {"meta": {"logMessages": [
                "Program data: ZGZsb3dfc2NvcmU= AA=="
            ]}}}}
        })
        .to_string()
        .into_bytes();
        let transaction = RawTransaction {
            signature: "multiple-data-fields".to_owned(),
            slot: 1,
            transaction_index: None,
            observed_at_ms: 0,
            payload,
            payload_kind: RawPayloadKind::LogsOnly,
            subscription_id: 1,
            subscription_target: None,
        };

        let outcome = decode_notification(&transaction).unwrap();
        assert!(outcome.events.is_empty());
        assert!(outcome.warnings.is_empty());
    }
}
