use std::{sync::Arc, time::Duration};

use anyhow::{Context, Result, bail};
use reqwest::{Client, StatusCode};
use serde::Deserialize;
use tokio::{
    sync::Mutex,
    time::{Instant, sleep},
};

use crate::config::Config;

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WindowStats {
    pub buy_volume: Option<f64>,
    pub sell_volume: Option<f64>,
    pub num_buys: Option<u64>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TokenSnapshot {
    pub id: String,
    pub usd_price: Option<f64>,
    pub mcap: Option<f64>,
    pub fdv: Option<f64>,
    pub liquidity: Option<f64>,
    pub stats5m: Option<WindowStats>,
}

impl TokenSnapshot {
    pub fn market_cap(&self) -> Option<f64> {
        self.mcap.or(self.fdv)
    }
    pub fn buy_volume(&self) -> f64 {
        self.stats5m
            .as_ref()
            .and_then(|s| s.buy_volume)
            .unwrap_or(0.0)
    }
    pub fn sell_volume(&self) -> f64 {
        self.stats5m
            .as_ref()
            .and_then(|s| s.sell_volume)
            .unwrap_or(0.0)
    }
    pub fn buy_share(&self) -> f64 {
        let total = self.buy_volume() + self.sell_volume();
        if total > 0.0 {
            self.buy_volume() / total
        } else {
            0.0
        }
    }
}

#[derive(Clone)]
pub struct JupiterClient {
    http: Client,
    base: String,
    api_key: Option<String>,
    last_request: Arc<Mutex<Instant>>,
    spacing: Duration,
}

impl JupiterClient {
    pub fn new(config: &Config) -> Result<Self> {
        Ok(Self {
            http: Client::builder()
                .timeout(Duration::from_secs(20))
                .user_agent("kill-trenches-rl-collector/0.1")
                .build()?,
            base: config.jupiter_base.trim_end_matches('/').to_owned(),
            api_key: config.jupiter_api_key.clone(),
            last_request: Arc::new(Mutex::new(Instant::now() - Duration::from_secs(3))),
            spacing: if config.jupiter_api_key.is_some() {
                Duration::from_millis(1_100)
            } else {
                Duration::from_millis(2_100)
            },
        })
    }

    pub async fn trending(&self) -> Result<Vec<TokenSnapshot>> {
        self.get(&format!("{}/toptrending/5m?limit=100", self.base))
            .await
    }

    pub async fn lookup(&self, mint: &str) -> Result<Option<TokenSnapshot>> {
        let url =
            reqwest::Url::parse_with_params(&format!("{}/search", self.base), &[("query", mint)])?;
        Ok(self
            .get(url.as_str())
            .await?
            .into_iter()
            .find(|item| item.id == mint))
    }

    async fn get(&self, url: &str) -> Result<Vec<TokenSnapshot>> {
        let mut delay = Duration::from_secs(1);
        for attempt in 1..=4 {
            let mut last = self.last_request.lock().await;
            let elapsed = last.elapsed();
            if elapsed < self.spacing {
                sleep(self.spacing - elapsed).await;
            }
            *last = Instant::now();
            drop(last);
            let mut request = self.http.get(url);
            if let Some(key) = &self.api_key {
                request = request.header("x-api-key", key);
            }
            match request.send().await {
                Ok(response) if response.status().is_success() => {
                    return response
                        .json()
                        .await
                        .context("invalid Jupiter token response");
                }
                Ok(response)
                    if response.status() == StatusCode::TOO_MANY_REQUESTS
                        || response.status().is_server_error() =>
                {
                    if attempt == 4 {
                        bail!("Jupiter returned {}", response.status());
                    }
                }
                Ok(response) => bail!(
                    "Jupiter returned {}: {}",
                    response.status(),
                    response.text().await.unwrap_or_default()
                ),
                Err(error) if attempt == 4 => return Err(error).context("Jupiter request failed"),
                Err(_) => {}
            }
            sleep(delay).await;
            delay *= 2;
        }
        unreachable!()
    }
}
