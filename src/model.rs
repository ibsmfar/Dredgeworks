use anyhow::{Context, Result, bail};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use chrono::Utc;
use serde_json::Value;

#[derive(Debug)]
pub enum CollectedRecord {
    Transaction(RawTransaction),
    CurveAccount(RawCurveAccountUpdate),
}

#[derive(Debug)]
pub struct RawTransaction {
    pub signature: String,
    pub slot: u64,
    pub transaction_index: Option<u64>,
    pub observed_at_ms: i64,
    pub payload: Vec<u8>,
    pub payload_kind: RawPayloadKind,
    pub subscription_id: u64,
    pub subscription_target: Option<SubscriptionTarget>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct MintWatchRequest {
    pub mint: String,
    pub bonding_curve: String,
    pub launched_at: i64,
    pub uri: String,
    pub is_mayhem_mode: bool,
    pub initial_virtual_token_reserves: u64,
    pub initial_virtual_quote_reserves: u64,
}

#[derive(Debug)]
pub struct RawCurveAccountUpdate {
    pub mint: String,
    pub bonding_curve: String,
    pub slot: u64,
    pub observed_at_ms: i64,
    pub lamports: u64,
    pub owner: String,
    pub account_data: Vec<u8>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum SubscriptionTarget {
    LaunchDiscovery(String),
    MintLogs(String),
    BondingCurve { mint: String, account: String },
    Program(String),
}

impl SubscriptionTarget {
    pub fn kind(&self) -> &'static str {
        match self {
            Self::LaunchDiscovery(_) => "launch_discovery",
            Self::MintLogs(_) => "mint",
            Self::BondingCurve { .. } => "bonding_curve",
            Self::Program(_) => "program",
        }
    }

    pub fn address(&self) -> &str {
        match self {
            Self::LaunchDiscovery(address) | Self::MintLogs(address) | Self::Program(address) => {
                address
            }
            Self::BondingCurve { account, .. } => account,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RawPayloadKind {
    FullTransaction,
    LogsOnly,
}

impl RawPayloadKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::FullTransaction => "full_transaction",
            Self::LogsOnly => "logs_only",
        }
    }
}

pub enum IncomingMessage {
    Transaction(RawTransaction),
    AccountUpdate(RawAccountUpdate),
    Subscribed {
        request_id: u64,
        subscription_id: u64,
    },
    RequestAcknowledged(u64),
    Ignored(IgnoreReason),
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum IgnoreReason {
    FailedTransaction,
    UnknownMessage,
}

pub struct RawAccountUpdate {
    pub subscription_id: u64,
    pub slot: u64,
    pub observed_at_ms: i64,
    pub lamports: u64,
    pub owner: String,
    pub account_data: Vec<u8>,
}

impl IncomingMessage {
    pub fn parse(payload: &[u8]) -> Result<Self> {
        let value: Value = serde_json::from_slice(payload).context("invalid JSON message")?;

        if let Some(error) = value.get("error") {
            bail!("subscription server returned an error: {error}");
        }

        if let Some(request_id) = value.get("id").and_then(Value::as_u64) {
            if let Some(subscription_id) = value.get("result").and_then(Value::as_u64) {
                return Ok(Self::Subscribed {
                    request_id,
                    subscription_id,
                });
            }
            if value.get("result").and_then(Value::as_bool).is_some() {
                return Ok(Self::RequestAcknowledged(request_id));
            }
        }

        match value.get("method").and_then(Value::as_str) {
            Some("transactionNotification") => Self::parse_transaction_notification(value, payload),
            Some("logsNotification") => Self::parse_logs_notification(value, payload),
            Some("accountNotification") => Self::parse_account_notification(value),
            _ => Ok(Self::Ignored(IgnoreReason::UnknownMessage)),
        }
    }

    fn parse_transaction_notification(value: Value, payload: &[u8]) -> Result<Self> {
        let result = value
            .pointer("/params/result")
            .context("transaction notification is missing params.result")?;
        let subscription_id = value
            .pointer("/params/subscription")
            .and_then(Value::as_u64)
            .context("transaction notification is missing a subscription id")?;
        let signature = result
            .get("signature")
            .and_then(Value::as_str)
            .context("transaction notification is missing a signature")?
            .to_owned();
        let slot = result
            .get("slot")
            .and_then(Value::as_u64)
            .context("transaction notification is missing a slot")?;

        Ok(Self::Transaction(RawTransaction {
            signature,
            slot,
            transaction_index: result.get("transactionIndex").and_then(Value::as_u64),
            observed_at_ms: Utc::now().timestamp_millis(),
            payload: payload.to_vec(),
            payload_kind: RawPayloadKind::FullTransaction,
            subscription_id,
            subscription_target: None,
        }))
    }

    fn parse_logs_notification(value: Value, payload: &[u8]) -> Result<Self> {
        let result = value
            .pointer("/params/result")
            .context("logs notification is missing params.result")?;
        let subscription_id = value
            .pointer("/params/subscription")
            .and_then(Value::as_u64)
            .context("logs notification is missing a subscription id")?;
        let event = result
            .get("value")
            .context("logs notification is missing its value")?;
        if !event.get("err").is_none_or(Value::is_null) {
            return Ok(Self::Ignored(IgnoreReason::FailedTransaction));
        }

        let signature = event
            .get("signature")
            .and_then(Value::as_str)
            .context("logs notification is missing a signature")?
            .to_owned();
        let slot = result
            .pointer("/context/slot")
            .and_then(Value::as_u64)
            .context("logs notification is missing a slot")?;

        Ok(Self::Transaction(RawTransaction {
            signature,
            slot,
            transaction_index: None,
            observed_at_ms: Utc::now().timestamp_millis(),
            payload: payload.to_vec(),
            payload_kind: RawPayloadKind::LogsOnly,
            subscription_id,
            subscription_target: None,
        }))
    }

    fn parse_account_notification(value: Value) -> Result<Self> {
        let result = value
            .pointer("/params/result")
            .context("account notification is missing params.result")?;
        let subscription_id = value
            .pointer("/params/subscription")
            .and_then(Value::as_u64)
            .context("account notification is missing a subscription id")?;
        let account = result
            .get("value")
            .context("account notification is missing its value")?;
        let encoded = account
            .pointer("/data/0")
            .and_then(Value::as_str)
            .or_else(|| account.get("data").and_then(Value::as_str))
            .context("account notification is missing base64 data")?;
        let account_data = STANDARD
            .decode(encoded)
            .context("account notification contains invalid base64 data")?;

        Ok(Self::AccountUpdate(RawAccountUpdate {
            subscription_id,
            slot: result
                .pointer("/context/slot")
                .and_then(Value::as_u64)
                .context("account notification is missing a slot")?,
            observed_at_ms: Utc::now().timestamp_millis(),
            lamports: account
                .get("lamports")
                .and_then(Value::as_u64)
                .context("account notification is missing lamports")?,
            owner: account
                .get("owner")
                .and_then(Value::as_str)
                .context("account notification is missing owner")?
                .to_owned(),
            account_data,
        }))
    }
}

#[cfg(test)]
mod tests {
    use base64::{Engine as _, engine::general_purpose::STANDARD};

    use super::IncomingMessage;

    #[test]
    fn parses_transaction_notification() {
        let payload = br#"{
          "jsonrpc":"2.0",
          "method":"transactionNotification",
          "params":{"subscription":7,"result":{
            "signature":"test-signature",
            "slot":224341380,
            "transactionIndex":42,
            "transaction":{"transaction":["abc","base64"],"meta":{"err":null}}
          }}
        }"#;

        let message = IncomingMessage::parse(payload).unwrap();
        let IncomingMessage::Transaction(transaction) = message else {
            panic!("expected a transaction notification")
        };
        assert_eq!(transaction.signature, "test-signature");
        assert_eq!(transaction.slot, 224341380);
        assert_eq!(transaction.transaction_index, Some(42));
        assert_eq!(
            transaction.payload_kind,
            super::RawPayloadKind::FullTransaction
        );
        assert_eq!(transaction.payload, payload);
    }

    #[test]
    fn parses_subscription_confirmation() {
        let message = IncomingMessage::parse(br#"{"jsonrpc":"2.0","result":91,"id":1}"#).unwrap();
        let IncomingMessage::Subscribed {
            request_id,
            subscription_id,
        } = message
        else {
            panic!("expected subscription confirmation")
        };
        assert_eq!(request_id, 1);
        assert_eq!(subscription_id, 91);
    }

    #[test]
    fn parses_standard_logs_notification() {
        let payload = br#"{
          "jsonrpc":"2.0",
          "method":"logsNotification",
          "params":{"subscription":9,"result":{
            "context":{"slot":55},
            "value":{"signature":"log-signature","err":null,"logs":["Program data: abc"]}
          }}
        }"#;

        let message = IncomingMessage::parse(payload).unwrap();
        let IncomingMessage::Transaction(transaction) = message else {
            panic!("expected a logs notification")
        };
        assert_eq!(transaction.signature, "log-signature");
        assert_eq!(transaction.slot, 55);
        assert_eq!(transaction.transaction_index, None);
        assert_eq!(transaction.payload_kind, super::RawPayloadKind::LogsOnly);
    }

    #[test]
    fn parses_compact_account_notification() {
        let encoded = STANDARD.encode([1_u8, 2, 3, 4]);
        let payload = format!(
            r#"{{"jsonrpc":"2.0","method":"accountNotification","params":{{
              "subscription":12,"result":{{"context":{{"slot":99}},"value":{{
                "lamports":123,"owner":"pump","data":["{encoded}","base64"]
              }}}}
            }}}}"#
        );
        let message = IncomingMessage::parse(payload.as_bytes()).unwrap();
        let IncomingMessage::AccountUpdate(update) = message else {
            panic!("expected an account notification")
        };
        assert_eq!(update.subscription_id, 12);
        assert_eq!(update.slot, 99);
        assert_eq!(update.lamports, 123);
        assert_eq!(update.account_data, [1, 2, 3, 4]);
    }
}
