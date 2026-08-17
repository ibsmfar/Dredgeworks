use std::time::Duration;

use anyhow::{Context, Result, bail};
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::{
    sync::{mpsc, watch},
    time,
};
use tokio_tungstenite::{connect_async, tungstenite::Message};
use tracing::{info, warn};

use crate::{config::Config, model::ObservedTransaction};

pub async fn run(
    config: Config,
    sender: mpsc::Sender<ObservedTransaction>,
    mut shutdown: watch::Receiver<bool>,
) -> Result<()> {
    let mut backoff_seconds = 1_u64;
    loop {
        if *shutdown.borrow() {
            return Ok(());
        }
        match run_connection(&config, &sender, &mut shutdown).await {
            Ok(()) if *shutdown.borrow() => return Ok(()),
            Ok(()) => warn!("wallet WebSocket closed; reconnecting"),
            Err(error) => warn!(%error, "wallet WebSocket failed; reconnecting"),
        }
        tokio::select! {
            _ = time::sleep(Duration::from_secs(backoff_seconds)) => {}
            _ = shutdown.changed() => {
                if *shutdown.borrow() { return Ok(()); }
            }
        }
        backoff_seconds = (backoff_seconds * 2).min(30);
    }
}

async fn run_connection(
    config: &Config,
    sender: &mpsc::Sender<ObservedTransaction>,
    shutdown: &mut watch::Receiver<bool>,
) -> Result<()> {
    let (socket, _) = connect_async(&config.websocket_url)
        .await
        .context("could not connect to Helius WebSocket")?;
    let (mut writer, mut reader) = socket.split();
    writer
        .send(Message::Text(
            subscription_request(config).to_string().into(),
        ))
        .await?;
    info!(
        wallets = config.wallets.len(),
        "wallet WebSocket connected; subscribing"
    );

    let mut heartbeat = time::interval(Duration::from_secs(30));
    heartbeat.set_missed_tick_behavior(time::MissedTickBehavior::Delay);
    loop {
        tokio::select! {
            _ = shutdown.changed() => {
                if *shutdown.borrow() {
                    let _ = writer.send(Message::Close(None)).await;
                    return Ok(());
                }
            }
            _ = heartbeat.tick() => {
                writer.send(Message::Ping(Vec::new().into())).await?;
            }
            message = reader.next() => {
                let Some(message) = message else { return Ok(()); };
                match message.context("wallet WebSocket read failed")? {
                    Message::Text(text) => handle_payload(text.as_bytes(), config, sender).await?,
                    Message::Binary(bytes) => handle_payload(&bytes, config, sender).await?,
                    Message::Ping(payload) => writer.send(Message::Pong(payload)).await?,
                    Message::Close(_) => return Ok(()),
                    _ => {}
                }
            }
        }
    }
}

async fn handle_payload(
    payload: &[u8],
    config: &Config,
    sender: &mpsc::Sender<ObservedTransaction>,
) -> Result<()> {
    let value: Value = serde_json::from_slice(payload).context("invalid WebSocket JSON")?;
    if let Some(error) = value.get("error") {
        bail!("Helius subscription error: {error}");
    }
    if value.get("id").is_some() {
        if let Some(subscription_id) = value.get("result").and_then(Value::as_u64) {
            info!(subscription_id, "wallet transaction subscription active");
        }
        return Ok(());
    }
    if value.get("method").and_then(Value::as_str) != Some("transactionNotification") {
        return Ok(());
    }
    let observation = ObservedTransaction::parse(payload, &config.wallets)?;
    sender
        .send(observation)
        .await
        .context("wallet storage writer stopped")
}

fn subscription_request(config: &Config) -> Value {
    json!({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "transactionSubscribe",
        "params": [{
            "vote": false,
            "failed": false,
            "accountInclude": config.wallets,
            "tokenAccounts": "balanceChanged"
        }, {
            "commitment": config.commitment,
            "encoding": "jsonParsed",
            "transactionDetails": "full",
            "showRewards": false,
            "maxSupportedTransactionVersion": 0
        }]
    })
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use crate::config::Config;

    use super::subscription_request;

    #[test]
    fn subscribes_to_all_wallets_and_excludes_failures() {
        let config = Config {
            websocket_url: "wss://example.invalid".into(),
            database_path: PathBuf::from("watcher.sqlite"),
            wallets: vec!["one".into(), "two".into()],
            commitment: "confirmed".into(),
            channel_capacity: 10,
            paper_wake_addr: None,
        };
        let request = subscription_request(&config);
        assert_eq!(request["params"][0]["failed"], false);
        assert_eq!(request["params"][0]["accountInclude"][1], "two");
        assert_eq!(request["params"][0]["tokenAccounts"], "balanceChanged");
        assert_eq!(request["params"][1]["encoding"], "jsonParsed");
    }
}
