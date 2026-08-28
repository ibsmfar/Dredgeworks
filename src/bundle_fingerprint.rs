use std::{
    collections::{HashMap, HashSet},
    time::Instant,
};

use anyhow::{Context, Result, bail};
use reqwest::Client;
use serde::Serialize;
use serde_json::{Value, json};

const MAX_BUNDLE_TRANSACTIONS: usize = 5;
const EARLY_WINDOW_SECONDS: i64 = 120;
const MAX_LAUNCH_TRANSACTIONS: usize = 256;
const MAX_BALANCE_ACCOUNTS: usize = 100;

#[derive(Clone, Debug, Serialize)]
pub struct BundledBuy {
    pub transaction_index: u64,
    pub signature: String,
    pub buyer: String,
    pub token_account: String,
    pub tokens_received: f64,
    pub supply_pct: f64,
    pub is_creation_transaction: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct EarlyBuyer {
    pub buyer: String,
    pub tokens_at_launch_snapshot: f64,
    pub launch_snapshot_supply_pct: f64,
    pub tokens_remaining: f64,
    pub remaining_supply_pct: f64,
    pub token_accounts_checked: usize,
}

#[derive(Clone, Debug, Serialize)]
pub struct BundleFingerprint {
    pub mint: String,
    pub creation_slot: u64,
    pub creation_signature: String,
    pub creation_block_time: i64,
    pub total_supply: f64,
    pub creation_buy_supply_pct: f64,
    pub bundled_supply_pct: f64,
    pub bundled_tokens: f64,
    pub bundled_transactions: usize,
    pub bundled_buyers: usize,
    pub bundle_sequence_complete: bool,
    pub buys: Vec<BundledBuy>,
    pub early_window_seconds: i64,
    pub early_window_observed_seconds: i64,
    pub early_window_complete: bool,
    pub early_cohort_supply_pct: f64,
    pub early_cohort_tokens: f64,
    pub early_cohort_remaining_supply_pct: f64,
    pub early_cohort_remaining_tokens: f64,
    pub early_cohort_retention_pct: f64,
    pub early_cohort_transactions: usize,
    pub early_cohort_buyers: usize,
    pub early_accounts_checked: usize,
    pub early_accounts_truncated: bool,
    pub early_buyers: Vec<EarlyBuyer>,
    pub remaining_balances_refreshed: bool,
    pub runtime_ms: u128,
}

#[derive(Clone, Debug)]
struct TokenDelta {
    buyer: String,
    token_account: String,
    tokens_received: f64,
}

#[derive(Clone, Debug)]
struct EarlyAccount {
    buyer: String,
    token_account: String,
    tokens_at_launch_snapshot: f64,
}

struct LaunchAnalysis {
    fingerprint: BundleFingerprint,
    accounts: Vec<EarlyAccount>,
}

pub async fn fetch_bundle_fingerprint(
    http: &Client,
    rpc_url: &str,
    mint: &str,
) -> Result<BundleFingerprint> {
    let started = Instant::now();
    let response = http
        .post(rpc_url)
        .json(&json!({
            "jsonrpc": "2.0", "id": 1,
            "method": "getTransactionsForAddress",
            "params": [mint, {
                "transactionDetails": "full", "sortOrder": "asc",
                "limit": MAX_LAUNCH_TRANSACTIONS, "commitment": "finalized",
                "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
                "filters": { "status": "succeeded" }
            }]
        }))
        .send()
        .await
        .context("Helius launch-fingerprint request failed")?
        .error_for_status()
        .context("Helius launch-fingerprint HTTP error")?
        .json::<Value>()
        .await
        .context("Helius returned invalid launch-fingerprint JSON")?;
    if let Some(error) = response.get("error") {
        bail!("Helius getTransactionsForAddress error: {error}");
    }

    let mut analysis = analyze_launch_transactions(mint, &response)?;
    refresh_remaining_balances(http, rpc_url, &mut analysis).await?;
    analysis.fingerprint.runtime_ms = started.elapsed().as_millis();
    Ok(analysis.fingerprint)
}

pub async fn fetch_initial_bundle_fingerprint(
    http: &Client,
    rpc_url: &str,
    mint: &str,
) -> Result<BundleFingerprint> {
    let started = Instant::now();
    let response = http
        .post(rpc_url)
        .json(&json!({
            "jsonrpc": "2.0", "id": 1,
            "method": "getTransactionsForAddress",
            "params": [mint, {
                "transactionDetails": "full", "sortOrder": "asc",
                "limit": MAX_LAUNCH_TRANSACTIONS, "commitment": "finalized",
                "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
                "filters": { "status": "succeeded" }
            }]
        }))
        .send()
        .await
        .context("Helius launch-fingerprint request failed")?
        .error_for_status()
        .context("Helius launch-fingerprint HTTP error")?
        .json::<Value>()
        .await
        .context("Helius returned invalid launch-fingerprint JSON")?;
    if let Some(error) = response.get("error") {
        bail!("Helius getTransactionsForAddress error: {error}");
    }
    let mut analysis = analyze_launch_transactions(mint, &response)?;
    analysis.fingerprint.runtime_ms = started.elapsed().as_millis();
    Ok(analysis.fingerprint)
}

pub fn analyze_transactions(mint: &str, response: &Value) -> Result<BundleFingerprint> {
    Ok(analyze_launch_transactions(mint, response)?.fingerprint)
}

fn analyze_launch_transactions(mint: &str, response: &Value) -> Result<LaunchAnalysis> {
    let transactions = response
        .pointer("/result/data")
        .and_then(Value::as_array)
        .context("Helius response is missing result.data")?;
    let creation_position = transactions
        .iter()
        .position(is_creation_transaction)
        .context("Pump.fun creation transaction was not found in the earliest transactions")?;
    let creation = &transactions[creation_position];
    let creation_slot = u64_field(creation, "slot")?;
    let creation_index = u64_field(creation, "transactionIndex")?;
    let creation_signature = signature(creation)?.to_owned();
    let creation_block_time = i64_field(creation, "blockTime")?;
    let total_supply = creation
        .pointer("/meta/postTokenBalances")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter(|balance| balance.get("mint").and_then(Value::as_str) == Some(mint))
        .filter_map(token_amount)
        .sum::<f64>();
    if total_supply <= 0.0 {
        bail!("creation transaction contains no positive supply for mint {mint}");
    }

    let mut buys = Vec::new();
    let mut expected_index = creation_index;
    let mut processed_transactions = 0;
    let mut bundle_sequence_complete = false;
    for transaction in transactions.iter().skip(creation_position) {
        if processed_transactions == MAX_BUNDLE_TRANSACTIONS {
            break;
        }
        if u64_field(transaction, "slot")? != creation_slot {
            bundle_sequence_complete = true;
            break;
        }
        let transaction_index = u64_field(transaction, "transactionIndex")?;
        if transaction_index != expected_index || !has_instruction(transaction, "Instruction: Buy")
        {
            bundle_sequence_complete = true;
            break;
        }
        let deltas = positive_signer_token_deltas(transaction, mint);
        if deltas.is_empty() {
            bundle_sequence_complete = true;
            break;
        }
        let transaction_signature = signature(transaction)?.to_owned();
        let is_creation = transaction_index == creation_index;
        for delta in deltas {
            buys.push(BundledBuy {
                transaction_index,
                signature: transaction_signature.clone(),
                buyer: delta.buyer,
                token_account: delta.token_account,
                tokens_received: delta.tokens_received,
                supply_pct: delta.tokens_received / total_supply * 100.0,
                is_creation_transaction: is_creation,
            });
        }
        processed_transactions += 1;
        expected_index += 1;
    }

    let bundled_tokens = buys.iter().map(|buy| buy.tokens_received).sum::<f64>();
    let creation_buy_tokens = buys
        .iter()
        .filter(|buy| buy.is_creation_transaction)
        .map(|buy| buy.tokens_received)
        .sum::<f64>();
    let bundled_transactions = buys
        .iter()
        .map(|buy| buy.transaction_index)
        .collect::<HashSet<_>>()
        .len();
    let bundled_buyers = buys
        .iter()
        .map(|buy| buy.buyer.as_str())
        .collect::<HashSet<_>>()
        .len();

    let window_end = creation_block_time + EARLY_WINDOW_SECONDS;
    let mut early_transactions = HashSet::new();
    let mut early_accounts: HashMap<(String, String), f64> = HashMap::new();
    let mut last_seen_block_time = creation_block_time;
    for transaction in transactions.iter().skip(creation_position) {
        let block_time = i64_field(transaction, "blockTime")?;
        last_seen_block_time = last_seen_block_time.max(block_time);
        if block_time > window_end {
            break;
        }
        if has_instruction(transaction, "Instruction: Buy") {
            let deltas = positive_signer_token_deltas(transaction, mint);
            if !deltas.is_empty() {
                early_transactions.insert(signature(transaction)?.to_owned());
                for delta in deltas {
                    early_accounts
                        .entry((delta.buyer, delta.token_account))
                        .or_insert(0.0);
                }
            }
        }
        for (owner, token_account, amount) in mint_token_balances(transaction, mint) {
            if let Some(balance) = early_accounts.get_mut(&(owner, token_account)) {
                *balance = amount;
            }
        }
    }

    let mut accounts = early_accounts
        .into_iter()
        .map(
            |((buyer, token_account), tokens_at_launch_snapshot)| EarlyAccount {
                buyer,
                token_account,
                tokens_at_launch_snapshot,
            },
        )
        .collect::<Vec<_>>();
    accounts.sort_by(|left, right| {
        right
            .tokens_at_launch_snapshot
            .total_cmp(&left.tokens_at_launch_snapshot)
    });
    let accounts_truncated = accounts.len() > MAX_BALANCE_ACCOUNTS;
    accounts.truncate(MAX_BALANCE_ACCOUNTS);
    let early_tokens = accounts
        .iter()
        .map(|account| account.tokens_at_launch_snapshot)
        .sum::<f64>();
    let early_buyers_count = accounts
        .iter()
        .map(|account| account.buyer.as_str())
        .collect::<HashSet<_>>()
        .len();
    let early_window_complete =
        last_seen_block_time >= window_end || transactions.len() < MAX_LAUNCH_TRANSACTIONS;

    let mut fingerprint = BundleFingerprint {
        mint: mint.to_owned(),
        creation_slot,
        creation_signature,
        creation_block_time,
        total_supply,
        creation_buy_supply_pct: creation_buy_tokens / total_supply * 100.0,
        bundled_supply_pct: bundled_tokens / total_supply * 100.0,
        bundled_tokens,
        bundled_transactions,
        bundled_buyers,
        bundle_sequence_complete,
        buys,
        early_window_seconds: EARLY_WINDOW_SECONDS,
        early_window_observed_seconds: (last_seen_block_time - creation_block_time)
            .clamp(0, EARLY_WINDOW_SECONDS),
        early_window_complete,
        early_cohort_supply_pct: early_tokens / total_supply * 100.0,
        early_cohort_tokens: early_tokens,
        early_cohort_remaining_supply_pct: 0.0,
        early_cohort_remaining_tokens: 0.0,
        early_cohort_retention_pct: 0.0,
        early_cohort_transactions: early_transactions.len(),
        early_cohort_buyers: early_buyers_count,
        early_accounts_checked: accounts.len(),
        early_accounts_truncated: accounts_truncated,
        early_buyers: Vec::new(),
        remaining_balances_refreshed: false,
        runtime_ms: 0,
    };
    fingerprint.early_buyers = summarize_early_buyers(&accounts, &[], total_supply);
    Ok(LaunchAnalysis {
        fingerprint,
        accounts,
    })
}

async fn refresh_remaining_balances(
    http: &Client,
    rpc_url: &str,
    analysis: &mut LaunchAnalysis,
) -> Result<()> {
    if analysis.accounts.is_empty() {
        return Ok(());
    }
    let pubkeys = analysis
        .accounts
        .iter()
        .map(|account| account.token_account.as_str())
        .collect::<Vec<_>>();
    let response = http
        .post(rpc_url)
        .json(&json!({
            "jsonrpc": "2.0", "id": 2, "method": "getMultipleAccounts",
            "params": [pubkeys, {"encoding": "jsonParsed", "commitment": "confirmed"}]
        }))
        .send()
        .await
        .context("Solana early-cohort balance request failed")?
        .error_for_status()
        .context("Solana early-cohort balance HTTP error")?
        .json::<Value>()
        .await
        .context("Solana returned invalid early-cohort balance JSON")?;
    if let Some(error) = response.get("error") {
        bail!("Solana getMultipleAccounts error: {error}");
    }
    let values = response
        .pointer("/result/value")
        .and_then(Value::as_array)
        .context("getMultipleAccounts response is missing result.value")?;
    let remaining = values.iter().map(account_token_amount).collect::<Vec<_>>();
    let remaining_tokens = remaining.iter().sum::<f64>();
    let launch_snapshot_tokens = analysis.fingerprint.early_cohort_tokens;
    analysis.fingerprint.early_cohort_remaining_tokens = remaining_tokens;
    analysis.fingerprint.early_cohort_remaining_supply_pct =
        remaining_tokens / analysis.fingerprint.total_supply * 100.0;
    analysis.fingerprint.early_cohort_retention_pct = if launch_snapshot_tokens > 0.0 {
        remaining_tokens / launch_snapshot_tokens * 100.0
    } else {
        0.0
    };
    analysis.fingerprint.early_buyers = summarize_early_buyers(
        &analysis.accounts,
        &remaining,
        analysis.fingerprint.total_supply,
    );
    analysis.fingerprint.remaining_balances_refreshed = true;
    Ok(())
}

fn summarize_early_buyers(
    accounts: &[EarlyAccount],
    remaining: &[f64],
    total_supply: f64,
) -> Vec<EarlyBuyer> {
    let mut buyers: HashMap<&str, (f64, f64, usize)> = HashMap::new();
    for (index, account) in accounts.iter().enumerate() {
        let entry = buyers.entry(&account.buyer).or_default();
        entry.0 += account.tokens_at_launch_snapshot;
        entry.1 += remaining.get(index).copied().unwrap_or(0.0);
        entry.2 += 1;
    }
    let mut summaries = buyers
        .into_iter()
        .map(
            |(buyer, (launch_snapshot, current, account_count))| EarlyBuyer {
                buyer: buyer.to_owned(),
                tokens_at_launch_snapshot: launch_snapshot,
                launch_snapshot_supply_pct: launch_snapshot / total_supply * 100.0,
                tokens_remaining: current,
                remaining_supply_pct: current / total_supply * 100.0,
                token_accounts_checked: account_count,
            },
        )
        .collect::<Vec<_>>();
    summaries.sort_by(|left, right| {
        right
            .tokens_at_launch_snapshot
            .total_cmp(&left.tokens_at_launch_snapshot)
    });
    summaries
}

fn is_creation_transaction(transaction: &Value) -> bool {
    has_instruction(transaction, "Instruction: Create")
}

fn has_instruction(transaction: &Value, needle: &str) -> bool {
    transaction
        .pointer("/meta/logMessages")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .any(|message| message.contains(needle))
}

fn signers(transaction: &Value) -> HashSet<String> {
    transaction
        .pointer("/transaction/message/accountKeys")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter(|account| account.get("signer").and_then(Value::as_bool) == Some(true))
        .filter_map(|account| account.get("pubkey").and_then(Value::as_str))
        .map(str::to_owned)
        .collect()
}

fn account_pubkey(transaction: &Value, index: u64) -> Option<String> {
    let account = transaction
        .pointer("/transaction/message/accountKeys")?
        .as_array()?
        .get(index as usize)?;
    account
        .get("pubkey")
        .and_then(Value::as_str)
        .or_else(|| account.as_str())
        .map(str::to_owned)
}

fn mint_token_balances(transaction: &Value, mint: &str) -> Vec<(String, String, f64)> {
    transaction
        .pointer("/meta/postTokenBalances")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter(|balance| balance.get("mint").and_then(Value::as_str) == Some(mint))
        .filter_map(|balance| {
            let owner = balance.get("owner")?.as_str()?.to_owned();
            let index = balance.get("accountIndex")?.as_u64()?;
            let token_account = account_pubkey(transaction, index)?;
            Some((owner, token_account, token_amount(balance)?))
        })
        .collect()
}

fn positive_signer_token_deltas(transaction: &Value, mint: &str) -> Vec<TokenDelta> {
    let signer_set = signers(transaction);
    let mut pre_balances = HashMap::new();
    for balance in transaction
        .pointer("/meta/preTokenBalances")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter(|balance| balance.get("mint").and_then(Value::as_str) == Some(mint))
    {
        if let (Some(index), Some(amount)) = (
            balance.get("accountIndex").and_then(Value::as_u64),
            token_amount(balance),
        ) {
            pre_balances.insert(index, amount);
        }
    }
    transaction
        .pointer("/meta/postTokenBalances")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter(|balance| balance.get("mint").and_then(Value::as_str) == Some(mint))
        .filter_map(|balance| {
            let owner = balance.get("owner")?.as_str()?;
            if !signer_set.contains(owner) {
                return None;
            }
            let index = balance.get("accountIndex")?.as_u64()?;
            let delta = token_amount(balance)? - pre_balances.get(&index).copied().unwrap_or(0.0);
            let token_account = account_pubkey(transaction, index)?;
            (delta > 0.0).then(|| TokenDelta {
                buyer: owner.to_owned(),
                token_account,
                tokens_received: delta,
            })
        })
        .collect()
}

fn token_amount(balance: &Value) -> Option<f64> {
    balance
        .pointer("/uiTokenAmount/uiAmountString")
        .and_then(Value::as_str)
        .and_then(|amount| amount.parse().ok())
}

fn account_token_amount(account: &Value) -> f64 {
    account
        .pointer("/data/parsed/info/tokenAmount/uiAmountString")
        .and_then(Value::as_str)
        .and_then(|amount| amount.parse().ok())
        .unwrap_or(0.0)
}

fn signature(transaction: &Value) -> Result<&str> {
    transaction
        .pointer("/transaction/signatures/0")
        .and_then(Value::as_str)
        .context("transaction is missing its signature")
}

fn u64_field(transaction: &Value, field: &str) -> Result<u64> {
    transaction
        .get(field)
        .and_then(Value::as_u64)
        .with_context(|| format!("transaction is missing {field}"))
}

fn i64_field(transaction: &Value, field: &str) -> Result<i64> {
    transaction
        .get(field)
        .and_then(Value::as_i64)
        .with_context(|| format!("transaction is missing {field}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_response_is_rejected() {
        let error = analyze_transactions("mint", &json!({"result":{"data":[]}}))
            .expect_err("empty response should fail");
        assert!(error.to_string().contains("creation transaction"));
    }
}
