use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use anyhow::{Context, Result, bail};
use reqwest::{Client, StatusCode};
use tokio::{
    sync::Mutex,
    time::{Instant, sleep},
};

use crate::{config::Config, model::TokenSnapshot};
use tracing::warn;

#[derive(Clone)]
pub struct JupiterClient {
    http: Client,
    base: String,
    api_key: Option<String>,
    request_spacing: Duration,
    last_request: Arc<Mutex<Instant>>,
}

impl JupiterClient {
    pub fn new(config: &Config) -> Result<Self> {
        let http = Client::builder()
            .timeout(Duration::from_secs(20))
            .user_agent("kill-trenches-strategy5-paper/0.1")
            .build()
            .context("failed to construct HTTP client")?;
        Ok(Self {
            http,
            base: config.api_base.trim_end_matches('/').to_owned(),
            api_key: config.api_key.clone(),
            request_spacing: config.request_spacing,
            last_request: Arc::new(Mutex::new(
                Instant::now()
                    .checked_sub(config.request_spacing)
                    .unwrap_or_else(Instant::now),
            )),
        })
    }

    pub async fn trending(&self, limit: usize) -> Result<Vec<TokenSnapshot>> {
        self.get(&format!("{}/toptrending/5m?limit={limit}", self.base))
            .await
    }

    pub async fn lookup_many(&self, mints: &[String]) -> Result<Vec<TokenSnapshot>> {
        let mut output = Vec::new();
        for chunk in mints.chunks(100) {
            let query = chunk.join(",");
            let url = reqwest::Url::parse_with_params(
                &format!("{}/search", self.base),
                &[("query", query)],
            )?;
            output.extend(self.get(url.as_str()).await?);
        }
        Ok(output)
    }

    async fn get(&self, url: &str) -> Result<Vec<TokenSnapshot>> {
        let mut delay = Duration::from_secs(1);
        for attempt in 1..=4 {
            self.wait_for_rate_limit().await;
            let mut request = self.http.get(url);
            if let Some(key) = &self.api_key {
                request = request.header("x-api-key", key);
            }
            let mut server_delay = None;
            match request.send().await {
                Ok(response) if response.status().is_success() => {
                    return response
                        .json::<Vec<TokenSnapshot>>()
                        .await
                        .context("invalid Jupiter token response");
                }
                Ok(response)
                    if response.status() == StatusCode::TOO_MANY_REQUESTS
                        || response.status().is_server_error() =>
                {
                    let status = response.status();
                    if status == StatusCode::TOO_MANY_REQUESTS {
                        server_delay = rate_limit_reset_delay(&response);
                    }
                    if attempt == 4 {
                        bail!("Jupiter returned {status} after four attempts");
                    }
                    warn!(
                        attempt,
                        %status,
                        wait_seconds = server_delay.unwrap_or(delay).as_secs_f64(),
                        "Jupiter request throttled or unavailable; retrying"
                    );
                }
                Ok(response) => {
                    let status = response.status();
                    let body = response.text().await.unwrap_or_default();
                    bail!("Jupiter returned {status}: {body}");
                }
                Err(error) => {
                    if attempt == 4 {
                        return Err(error).context("Jupiter request failed after four attempts");
                    }
                }
            }
            sleep(server_delay.unwrap_or(delay)).await;
            if server_delay.is_none() {
                delay *= 2;
            }
        }
        unreachable!()
    }

    async fn wait_for_rate_limit(&self) {
        let mut last_request = self.last_request.lock().await;
        let elapsed = last_request.elapsed();
        if elapsed < self.request_spacing {
            sleep(self.request_spacing - elapsed).await;
        }
        *last_request = Instant::now();
    }
}

fn rate_limit_reset_delay(response: &reqwest::Response) -> Option<Duration> {
    let reset = response
        .headers()
        .get("x-ratelimit-reset")?
        .to_str()
        .ok()?
        .parse::<u64>()
        .ok()?;
    let now = SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_secs();
    Some(Duration::from_secs(reset.saturating_sub(now).max(1)))
}
