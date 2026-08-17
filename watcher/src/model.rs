use std::collections::{BTreeMap, BTreeSet, HashSet};

use anyhow::{Context, Result};
use chrono::Utc;
use serde_json::Value;

pub const WRAPPED_SOL_MINT: &str = "So11111111111111111111111111111111111111112";

#[derive(Debug)]
pub struct ObservedTransaction {
    pub signature: String,
    pub slot: u64,
    pub transaction_index: Option<u64>,
    pub observed_at_ms: i64,
    pub fee_lamports: Option<u64>,
    pub compute_units: Option<u64>,
    pub programs: Vec<String>,
    pub wallets: Vec<WalletTransaction>,
    pub raw_json: Vec<u8>,
}

#[derive(Debug)]
pub struct WalletTransaction {
    pub wallet: String,
    pub is_fee_payer: bool,
    pub sol_delta_lamports: i128,
    pub token_changes: Vec<TokenChange>,
}

impl WalletTransaction {
    pub fn wrapped_sol_delta_lamports(&self) -> i128 {
        self.token_changes
            .iter()
            .filter(|token| token.mint == WRAPPED_SOL_MINT)
            .map(TokenChange::delta_raw)
            .sum()
    }

    /// Cash flow in the Solana quote asset after netting native SOL and wrapped SOL.
    /// Wrapping and unwrapping cancel out, while fees and tips remain included.
    pub fn net_quote_flow_lamports(&self) -> i128 {
        self.sol_delta_lamports + self.wrapped_sol_delta_lamports()
    }
}

#[derive(Clone, Debug)]
pub struct TokenChange {
    pub mint: String,
    pub decimals: u8,
    pub pre_amount_raw: i128,
    pub post_amount_raw: i128,
}

impl TokenChange {
    pub fn delta_raw(&self) -> i128 {
        self.post_amount_raw - self.pre_amount_raw
    }
}

#[derive(Default)]
struct TokenAmounts {
    pre: i128,
    post: i128,
    decimals: u8,
}

impl ObservedTransaction {
    pub fn parse(payload: &[u8], watched_wallets: &[String]) -> Result<Self> {
        let value: Value = serde_json::from_slice(payload).context("invalid JSON notification")?;
        let result = value
            .pointer("/params/result")
            .context("notification is missing params.result")?;
        let signature = result
            .get("signature")
            .and_then(Value::as_str)
            .context("notification is missing a signature")?
            .to_owned();
        let slot = result
            .get("slot")
            .and_then(Value::as_u64)
            .context("notification is missing a slot")?;
        let transaction_index = result.get("transactionIndex").and_then(Value::as_u64);
        let transaction = result
            .get("transaction")
            .context("notification is missing transaction data")?;
        let meta = transaction
            .get("meta")
            .context("notification is missing transaction metadata")?;

        let account_keys = transaction
            .pointer("/transaction/message/accountKeys")
            .and_then(Value::as_array)
            .map(|keys| keys.iter().filter_map(account_key).collect::<Vec<_>>())
            .unwrap_or_default();
        let fee_payer = account_keys.first().cloned();
        let pre_balances = integer_array(meta.get("preBalances"));
        let post_balances = integer_array(meta.get("postBalances"));

        let watched = watched_wallets.iter().cloned().collect::<HashSet<_>>();
        let mut matched = account_keys
            .iter()
            .filter(|key| watched.contains(*key))
            .cloned()
            .collect::<BTreeSet<_>>();
        let mut token_amounts = BTreeMap::<(String, String), TokenAmounts>::new();
        collect_token_balances(
            meta.get("preTokenBalances"),
            true,
            &watched,
            &mut matched,
            &mut token_amounts,
        );
        collect_token_balances(
            meta.get("postTokenBalances"),
            false,
            &watched,
            &mut matched,
            &mut token_amounts,
        );

        let wallets = matched
            .into_iter()
            .map(|wallet| {
                let sol_delta_lamports = account_keys
                    .iter()
                    .enumerate()
                    .filter(|(_, key)| **key == wallet)
                    .map(|(index, _)| {
                        let pre = pre_balances.get(index).copied().unwrap_or_default();
                        let post = post_balances.get(index).copied().unwrap_or_default();
                        post - pre
                    })
                    .sum();
                let token_changes = token_amounts
                    .iter()
                    .filter(|((owner, _), amounts)| owner == &wallet && amounts.pre != amounts.post)
                    .map(|((_, mint), amounts)| TokenChange {
                        mint: mint.clone(),
                        decimals: amounts.decimals,
                        pre_amount_raw: amounts.pre,
                        post_amount_raw: amounts.post,
                    })
                    .collect();
                WalletTransaction {
                    is_fee_payer: fee_payer.as_deref() == Some(wallet.as_str()),
                    wallet,
                    sol_delta_lamports,
                    token_changes,
                }
            })
            .collect();

        let mut programs = BTreeSet::new();
        collect_programs(
            transaction.pointer("/transaction/message/instructions"),
            &mut programs,
        );
        if let Some(groups) = meta.get("innerInstructions").and_then(Value::as_array) {
            for group in groups {
                collect_programs(group.get("instructions"), &mut programs);
            }
        }

        Ok(Self {
            signature,
            slot,
            transaction_index,
            observed_at_ms: Utc::now().timestamp_millis(),
            fee_lamports: meta.get("fee").and_then(Value::as_u64),
            compute_units: meta.get("computeUnitsConsumed").and_then(Value::as_u64),
            programs: programs.into_iter().collect(),
            wallets,
            raw_json: payload.to_vec(),
        })
    }
}

fn account_key(value: &Value) -> Option<String> {
    value
        .as_str()
        .or_else(|| value.get("pubkey").and_then(Value::as_str))
        .map(str::to_owned)
}

fn integer_array(value: Option<&Value>) -> Vec<i128> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .map(|item| item.as_u64().map(i128::from).unwrap_or_default())
                .collect()
        })
        .unwrap_or_default()
}

fn collect_token_balances(
    value: Option<&Value>,
    is_pre: bool,
    watched: &HashSet<String>,
    matched: &mut BTreeSet<String>,
    amounts: &mut BTreeMap<(String, String), TokenAmounts>,
) {
    let Some(items) = value.and_then(Value::as_array) else {
        return;
    };
    for item in items {
        let Some(owner) = item.get("owner").and_then(Value::as_str) else {
            continue;
        };
        if !watched.contains(owner) {
            continue;
        }
        let Some(mint) = item.get("mint").and_then(Value::as_str) else {
            continue;
        };
        let raw = item
            .pointer("/uiTokenAmount/amount")
            .and_then(Value::as_str)
            .and_then(|amount| amount.parse::<i128>().ok())
            .unwrap_or_default();
        let decimals = item
            .pointer("/uiTokenAmount/decimals")
            .and_then(Value::as_u64)
            .and_then(|value| u8::try_from(value).ok())
            .unwrap_or_default();
        matched.insert(owner.to_owned());
        let entry = amounts
            .entry((owner.to_owned(), mint.to_owned()))
            .or_default();
        entry.decimals = decimals;
        if is_pre {
            entry.pre += raw;
        } else {
            entry.post += raw;
        }
    }
}

fn collect_programs(value: Option<&Value>, programs: &mut BTreeSet<String>) {
    let Some(instructions) = value.and_then(Value::as_array) else {
        return;
    };
    for instruction in instructions {
        if let Some(program) = instruction.get("programId").and_then(Value::as_str) {
            programs.insert(program.to_owned());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{ObservedTransaction, TokenChange, WRAPPED_SOL_MINT, WalletTransaction};

    #[test]
    fn parses_wallet_and_token_deltas() {
        let wallet = "2CQgjcdNEo7WtbQLpJTAVcC3Ga61pNvRDTgP5grzctFG";
        let payload = format!(
            r#"{{"params":{{"result":{{
              "signature":"sig","slot":10,"transactionIndex":2,
              "transaction":{{
                "transaction":{{"message":{{
                  "accountKeys":[{{"pubkey":"{wallet}"}},{{"pubkey":"program"}}],
                  "instructions":[{{"programId":"program"}}]
                }}}},
                "meta":{{"fee":5000,"computeUnitsConsumed":100,
                  "preBalances":[100000,1],"postBalances":[70000,1],
                  "preTokenBalances":[],
                  "postTokenBalances":[{{"owner":"{wallet}","mint":"mint",
                    "uiTokenAmount":{{"amount":"25","decimals":6}}}}],
                  "innerInstructions":[]
                }}
              }}
            }}}}}}"#
        );
        let transaction = ObservedTransaction::parse(payload.as_bytes(), &[wallet.into()]).unwrap();
        assert_eq!(transaction.slot, 10);
        assert_eq!(transaction.programs, ["program"]);
        assert_eq!(transaction.wallets.len(), 1);
        assert_eq!(transaction.wallets[0].sol_delta_lamports, -30_000);
        assert_eq!(transaction.wallets[0].token_changes[0].delta_raw(), 25);
    }

    #[test]
    fn nets_native_and_wrapped_sol_for_cash_flow() {
        let wallet = WalletTransaction {
            wallet: "wallet".into(),
            is_fee_payer: true,
            sol_delta_lamports: -3_005_000,
            token_changes: vec![TokenChange {
                mint: WRAPPED_SOL_MINT.into(),
                decimals: 9,
                pre_amount_raw: 0,
                post_amount_raw: 387_068,
            }],
        };
        assert_eq!(wallet.net_quote_flow_lamports(), -2_617_932);
    }
}
