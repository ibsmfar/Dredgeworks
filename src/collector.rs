use std::{collections::HashMap, time::Duration};

use anyhow::{Context, Result};
use chrono::Utc;
use futures_util::{Sink, SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::{
    sync::{mpsc, watch},
    time::{self, Instant},
};
use tokio_tungstenite::{connect_async, tungstenite::Message};
use tracing::{debug, info, warn};

use crate::{
    config::{CaptureScope, Config, StreamMode},
    model::{
        CollectedRecord, IgnoreReason, IncomingMessage, MintWatchRequest, RawCurveAccountUpdate,
        SubscriptionTarget,
    },
};

const FIRST_REQUEST_ID: u64 = 1;

#[derive(Debug)]
struct MintWatch {
    request: MintWatchRequest,
    full_expires_at: Instant,
    detail_expires_at: Instant,
    log_subscription_id: Option<u64>,
    log_pending_request_id: Option<u64>,
    curve_subscription_id: Option<u64>,
    curve_pending_request_id: Option<u64>,
    promoted: bool,
    control_sample: bool,
}

impl MintWatch {
    fn detail_is_live(&self, now: Instant) -> bool {
        self.detail_expires_at > now
    }

    fn full_is_live(&self, now: Instant) -> bool {
        self.full_expires_at > now
    }
}

#[derive(Default)]
struct TrafficStats {
    inbound_messages: u64,
    inbound_bytes: u64,
    transactions: u64,
    curve_updates: u64,
    failed_transactions: u64,
    unknown_messages: u64,
}

impl TrafficStats {
    fn log(&self, active_watches: usize) {
        info!(
            inbound_messages = self.inbound_messages,
            inbound_megabytes = format_args!("{:.2}", self.inbound_bytes as f64 / 1_000_000.0),
            transactions = self.transactions,
            curve_updates = self.curve_updates,
            failed_transactions = self.failed_transactions,
            unknown_messages = self.unknown_messages,
            active_watches,
            "WebSocket traffic totals"
        );
    }
}

pub async fn run(
    config: Config,
    event_tx: mpsc::Sender<CollectedRecord>,
    mut discovered_mints: mpsc::UnboundedReceiver<MintWatchRequest>,
    mut shutdown: watch::Receiver<bool>,
) -> Result<()> {
    let mut retry_delay = Duration::from_secs(1);
    let mut active_watches = HashMap::new();

    loop {
        if *shutdown.borrow() {
            return Ok(());
        }
        active_watches.retain(|_, state: &mut MintWatch| state.full_is_live(Instant::now()));

        match collect_connection(
            &config,
            &event_tx,
            &mut discovered_mints,
            &mut active_watches,
            &mut shutdown,
            &mut retry_delay,
        )
        .await
        {
            Ok(ConnectionEnd::Shutdown) => return Ok(()),
            Ok(ConnectionEnd::Disconnected) => {
                warn!(
                    retry_in_seconds = retry_delay.as_secs(),
                    "stream disconnected"
                );
            }
            Err(error) => {
                warn!(%error, retry_in_seconds = retry_delay.as_secs(), "stream failed");
            }
        }

        tokio::select! {
            _ = time::sleep(retry_delay) => {}
            changed = shutdown.changed() => {
                if changed.is_err() || *shutdown.borrow() {
                    return Ok(());
                }
            }
        }
        retry_delay = (retry_delay * 2).min(Duration::from_secs(30));
    }
}

enum ConnectionEnd {
    Shutdown,
    Disconnected,
}

async fn collect_connection(
    config: &Config,
    event_tx: &mpsc::Sender<CollectedRecord>,
    discovered_mints: &mut mpsc::UnboundedReceiver<MintWatchRequest>,
    active_watches: &mut HashMap<String, MintWatch>,
    shutdown: &mut watch::Receiver<bool>,
    retry_delay: &mut Duration,
) -> Result<ConnectionEnd> {
    let (socket, _) = connect_async(&config.websocket_url)
        .await
        .context("could not connect to Solana WebSocket")?;
    let (mut writer, mut reader) = socket.split();

    let mut next_request_id = FIRST_REQUEST_ID;
    let mut pending_targets = HashMap::new();
    let mut live_targets = HashMap::new();

    for account in &config.subscription_accounts {
        let request_id = take_request_id(&mut next_request_id);
        send_json(
            &mut writer,
            subscription_request(request_id, account, &config.commitment, config.stream_mode),
        )
        .await
        .context("could not send discovery subscription")?;
        let target = match config.capture_scope {
            CaptureScope::AllPump => SubscriptionTarget::Program(account.clone()),
            CaptureScope::Launches | CaptureScope::LaunchesAndFollowup => {
                SubscriptionTarget::LaunchDiscovery(account.clone())
            }
        };
        pending_targets.insert(request_id, target);
    }

    for state in active_watches.values_mut() {
        state.log_subscription_id = None;
        state.log_pending_request_id = None;
        state.curve_subscription_id = None;
        state.curve_pending_request_id = None;
    }
    let reconnect_mints = active_watches.keys().cloned().collect::<Vec<_>>();
    for mint in reconnect_mints {
        restore_watch(
            &mut writer,
            &mut next_request_id,
            &mut pending_targets,
            active_watches.get_mut(&mint).expect("watch exists"),
            config,
        )
        .await?;
    }

    *retry_delay = Duration::from_secs(1);
    info!(
        mode = %config.stream_mode,
        restored_mint_watches = active_watches.len(),
        "WebSocket connected; waiting for subscription confirmation"
    );
    let mut heartbeat = time::interval(Duration::from_secs(20));
    heartbeat.set_missed_tick_behavior(time::MissedTickBehavior::Delay);
    let mut expiry_check = time::interval(Duration::from_secs(1));
    expiry_check.set_missed_tick_behavior(time::MissedTickBehavior::Delay);
    let mut traffic_report = time::interval(Duration::from_secs(60));
    traffic_report.set_missed_tick_behavior(time::MissedTickBehavior::Delay);
    traffic_report.tick().await;
    let mut traffic = TrafficStats::default();
    let mut discovered_mints_open = true;

    loop {
        tokio::select! {
            changed = shutdown.changed() => {
                if changed.is_err() || *shutdown.borrow() {
                    traffic.log(active_watches.len());
                    let _ = writer.close().await;
                    return Ok(ConnectionEnd::Shutdown);
                }
            }
            _ = heartbeat.tick() => {
                writer.send(Message::Ping(Vec::new().into())).await
                    .context("could not send WebSocket heartbeat")?;
            }
            _ = traffic_report.tick() => traffic.log(active_watches.len()),
            _ = expiry_check.tick(), if config.capture_scope.tracks_new_mints() => {
                expire_subscriptions(
                    &mut writer,
                    &mut next_request_id,
                    &mut live_targets,
                    active_watches,
                    config.stream_mode,
                ).await?;
            }
            request = discovered_mints.recv(), if config.capture_scope.tracks_new_mints() && discovered_mints_open => {
                let Some(request) = request else {
                    discovered_mints_open = false;
                    continue;
                };
                add_watch(
                    &mut writer,
                    &mut next_request_id,
                    &mut pending_targets,
                    active_watches,
                    request,
                    config,
                ).await?;
            }
            message = reader.next() => {
                let Some(message) = message else {
                    traffic.log(active_watches.len());
                    return Ok(ConnectionEnd::Disconnected);
                };
                match message.context("WebSocket read failed")? {
                    Message::Text(text) => {
                        traffic.inbound_messages += 1;
                        traffic.inbound_bytes += text.len() as u64;
                        if !handle_payload(
                            text.as_bytes(), event_tx, &mut writer, &mut next_request_id,
                            &mut pending_targets, &mut live_targets, active_watches, config,
                            &mut traffic, shutdown,
                        ).await? {
                            traffic.log(active_watches.len());
                            let _ = writer.close().await;
                            return Ok(ConnectionEnd::Shutdown);
                        }
                    }
                    Message::Binary(bytes) => {
                        traffic.inbound_messages += 1;
                        traffic.inbound_bytes += bytes.len() as u64;
                        if !handle_payload(
                            &bytes, event_tx, &mut writer, &mut next_request_id,
                            &mut pending_targets, &mut live_targets, active_watches, config,
                            &mut traffic, shutdown,
                        ).await? {
                            traffic.log(active_watches.len());
                            let _ = writer.close().await;
                            return Ok(ConnectionEnd::Shutdown);
                        }
                    }
                    Message::Close(frame) => {
                        debug!(?frame, "server closed WebSocket");
                        traffic.log(active_watches.len());
                        return Ok(ConnectionEnd::Disconnected);
                    }
                    Message::Ping(bytes) => writer.send(Message::Pong(bytes)).await?,
                    Message::Pong(_) | Message::Frame(_) => {}
                }
            }
        }
    }
}

async fn restore_watch<S>(
    writer: &mut S,
    next_request_id: &mut u64,
    pending_targets: &mut HashMap<u64, SubscriptionTarget>,
    state: &mut MintWatch,
    config: &Config,
) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let now = Instant::now();
    if state.detail_is_live(now) {
        subscribe_logs(writer, next_request_id, pending_targets, state, config).await?;
    }
    if state.full_is_live(now) {
        subscribe_curve(writer, next_request_id, pending_targets, state, config).await?;
    }
    Ok(())
}

async fn add_watch<S>(
    writer: &mut S,
    next_request_id: &mut u64,
    pending_targets: &mut HashMap<u64, SubscriptionTarget>,
    active_watches: &mut HashMap<String, MintWatch>,
    request: MintWatchRequest,
    config: &Config,
) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let age_seconds = Utc::now().timestamp().saturating_sub(request.launched_at) as u64;
    if age_seconds >= config.price_watch_seconds {
        return Ok(());
    }
    let remaining = config.price_watch_seconds - age_seconds;
    let now = Instant::now();
    let control_sample = is_control_sample(&request.mint, config.control_sample_percent);
    let initial_detail_seconds = if control_sample {
        config.price_watch_seconds
    } else if is_generic_candidate(&request) {
        config.candidate_detailed_watch_seconds
    } else {
        config.detailed_watch_seconds
    };
    let detail_remaining = initial_detail_seconds.saturating_sub(age_seconds);
    let mint = request.mint.clone();
    let state = active_watches
        .entry(mint.clone())
        .or_insert_with(|| MintWatch {
            request: request.clone(),
            full_expires_at: now + Duration::from_secs(remaining),
            detail_expires_at: now + Duration::from_secs(detail_remaining),
            log_subscription_id: None,
            log_pending_request_id: None,
            curve_subscription_id: None,
            curve_pending_request_id: None,
            promoted: false,
            control_sample,
        });
    state.full_expires_at = state
        .full_expires_at
        .max(now + Duration::from_secs(remaining));
    state.detail_expires_at = state
        .detail_expires_at
        .max(now + Duration::from_secs(detail_remaining));

    if detail_remaining > 0 {
        subscribe_logs(writer, next_request_id, pending_targets, state, config).await?;
    }
    subscribe_curve(writer, next_request_id, pending_targets, state, config).await?;
    debug!(
        mint,
        detail_seconds = initial_detail_seconds,
        control_sample,
        active_mint_watches = active_watches.len(),
        "watching newly launched mint"
    );
    Ok(())
}

async fn subscribe_logs<S>(
    writer: &mut S,
    next_request_id: &mut u64,
    pending_targets: &mut HashMap<u64, SubscriptionTarget>,
    state: &mut MintWatch,
    config: &Config,
) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    if state.log_subscription_id.is_some() || state.log_pending_request_id.is_some() {
        return Ok(());
    }
    let request_id = take_request_id(next_request_id);
    send_json(
        writer,
        subscription_request(
            request_id,
            &state.request.mint,
            &config.commitment,
            config.stream_mode,
        ),
    )
    .await
    .context("could not subscribe to mint transaction detail")?;
    state.log_pending_request_id = Some(request_id);
    pending_targets.insert(
        request_id,
        SubscriptionTarget::MintLogs(state.request.mint.clone()),
    );
    Ok(())
}

async fn subscribe_curve<S>(
    writer: &mut S,
    next_request_id: &mut u64,
    pending_targets: &mut HashMap<u64, SubscriptionTarget>,
    state: &mut MintWatch,
    config: &Config,
) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    if state.curve_subscription_id.is_some() || state.curve_pending_request_id.is_some() {
        return Ok(());
    }
    let request_id = take_request_id(next_request_id);
    send_json(
        writer,
        account_subscription_request(request_id, &state.request.bonding_curve, &config.commitment),
    )
    .await
    .context("could not subscribe to bonding curve state")?;
    state.curve_pending_request_id = Some(request_id);
    pending_targets.insert(
        request_id,
        SubscriptionTarget::BondingCurve {
            mint: state.request.mint.clone(),
            account: state.request.bonding_curve.clone(),
        },
    );
    Ok(())
}

async fn expire_subscriptions<S>(
    writer: &mut S,
    next_request_id: &mut u64,
    live_targets: &mut HashMap<u64, SubscriptionTarget>,
    active_watches: &mut HashMap<String, MintWatch>,
    mode: StreamMode,
) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let now = Instant::now();
    for state in active_watches.values_mut() {
        if !state.detail_is_live(now)
            && let Some(subscription_id) = state.log_subscription_id.take()
        {
            live_targets.remove(&subscription_id);
            let request_id = take_request_id(next_request_id);
            send_json(
                writer,
                unsubscribe_request(request_id, subscription_id, mode),
            )
            .await?;
        }
    }

    let expired = active_watches
        .iter()
        .filter(|(_, state)| !state.full_is_live(now))
        .map(|(mint, _)| mint.clone())
        .collect::<Vec<_>>();
    for mint in expired {
        if let Some(state) = active_watches.remove(&mint) {
            if let Some(subscription_id) = state.log_subscription_id {
                live_targets.remove(&subscription_id);
                let request_id = take_request_id(next_request_id);
                send_json(
                    writer,
                    unsubscribe_request(request_id, subscription_id, mode),
                )
                .await?;
            }
            if let Some(subscription_id) = state.curve_subscription_id {
                live_targets.remove(&subscription_id);
                let request_id = take_request_id(next_request_id);
                send_json(
                    writer,
                    account_unsubscribe_request(request_id, subscription_id),
                )
                .await?;
            }
        }
    }
    Ok(())
}

async fn send_record(
    event_tx: &mpsc::Sender<CollectedRecord>,
    record: CollectedRecord,
    shutdown: &mut watch::Receiver<bool>,
) -> Result<bool> {
    let mut record = Some(record);
    loop {
        if *shutdown.borrow() {
            return Ok(false);
        }
        tokio::select! {
            permit = event_tx.reserve() => {
                let permit = permit.context("database writer stopped unexpectedly")?;
                permit.send(record.take().expect("record available"));
                return Ok(true);
            }
            changed = shutdown.changed() => {
                if changed.is_err() || *shutdown.borrow() {
                    return Ok(false);
                }
            }
        }
    }
}

#[allow(clippy::too_many_arguments)]
async fn handle_payload<S>(
    payload: &[u8],
    event_tx: &mpsc::Sender<CollectedRecord>,
    writer: &mut S,
    next_request_id: &mut u64,
    pending_targets: &mut HashMap<u64, SubscriptionTarget>,
    live_targets: &mut HashMap<u64, SubscriptionTarget>,
    active_watches: &mut HashMap<String, MintWatch>,
    config: &Config,
    traffic: &mut TrafficStats,
    shutdown: &mut watch::Receiver<bool>,
) -> Result<bool>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    match IncomingMessage::parse(payload)? {
        IncomingMessage::Transaction(mut transaction) => {
            traffic.transactions += 1;
            transaction.subscription_target =
                live_targets.get(&transaction.subscription_id).cloned();
            if !send_record(event_tx, CollectedRecord::Transaction(transaction), shutdown).await? {
                return Ok(false);
            }
        }
        IncomingMessage::AccountUpdate(update) => {
            traffic.curve_updates += 1;
            let Some(SubscriptionTarget::BondingCurve { mint, account }) =
                live_targets.get(&update.subscription_id).cloned()
            else {
                traffic.unknown_messages += 1;
                return Ok(true);
            };
            if let Some(state) = active_watches.get_mut(&mint)
                && should_promote(state, &update.account_data, config.promotion_multiple_bps)
            {
                state.promoted = true;
                state.detail_expires_at =
                    state.detail_expires_at.max(state.full_expires_at.min(
                        Instant::now() + Duration::from_secs(config.promotion_detail_seconds),
                    ));
                subscribe_logs(writer, next_request_id, pending_targets, state, config).await?;
                info!(
                    mint,
                    detail_seconds = config.promotion_detail_seconds,
                    "promoted mint to a transaction-detail burst"
                );
            }
            if !send_record(
                event_tx,
                CollectedRecord::CurveAccount(RawCurveAccountUpdate {
                    mint,
                    bonding_curve: account,
                    slot: update.slot,
                    observed_at_ms: update.observed_at_ms,
                    lamports: update.lamports,
                    owner: update.owner,
                    account_data: update.account_data,
                }),
                shutdown,
            )
            .await?
            {
                return Ok(false);
            }
        }
        IncomingMessage::Subscribed {
            request_id,
            subscription_id,
        } => {
            if let Some(target) = pending_targets.remove(&request_id) {
                let now = Instant::now();
                let keep = match &target {
                    SubscriptionTarget::MintLogs(mint) => {
                        active_watches.get_mut(mint).is_some_and(|state| {
                            state.log_pending_request_id = None;
                            if state.detail_is_live(now) {
                                state.log_subscription_id = Some(subscription_id);
                                true
                            } else {
                                false
                            }
                        })
                    }
                    SubscriptionTarget::BondingCurve { mint, .. } => {
                        active_watches.get_mut(mint).is_some_and(|state| {
                            state.curve_pending_request_id = None;
                            if state.full_is_live(now) {
                                state.curve_subscription_id = Some(subscription_id);
                                true
                            } else {
                                false
                            }
                        })
                    }
                    SubscriptionTarget::LaunchDiscovery(_) | SubscriptionTarget::Program(_) => true,
                };
                if keep {
                    live_targets.insert(subscription_id, target);
                } else {
                    let request_id = take_request_id(next_request_id);
                    match target {
                        SubscriptionTarget::BondingCurve { .. } => {
                            send_json(
                                writer,
                                account_unsubscribe_request(request_id, subscription_id),
                            )
                            .await?;
                        }
                        _ => {
                            send_json(
                                writer,
                                unsubscribe_request(
                                    request_id,
                                    subscription_id,
                                    config.stream_mode,
                                ),
                            )
                            .await?;
                        }
                    }
                }
                debug!(subscription_id, "subscription active");
            }
        }
        IncomingMessage::RequestAcknowledged(request_id) => {
            debug!(request_id, "unsubscribe request acknowledged");
        }
        IncomingMessage::Ignored(IgnoreReason::FailedTransaction) => {
            traffic.failed_transactions += 1;
        }
        IncomingMessage::Ignored(IgnoreReason::UnknownMessage) => {
            traffic.unknown_messages += 1;
        }
    }
    Ok(true)
}

fn should_promote(state: &MintWatch, data: &[u8], promotion_multiple_bps: u64) -> bool {
    if state.promoted || state.control_sample {
        return false;
    }
    let Ok(curve) = pump_rust_client::accounts::decode_bonding_curve(data) else {
        return false;
    };
    if curve.complete {
        return true;
    }
    let initial_token = state.request.initial_virtual_token_reserves as u128;
    let initial_quote = state.request.initial_virtual_quote_reserves as u128;
    let current_token = curve.virtual_token_reserves as u128;
    let current_quote = curve.virtual_quote_reserves as u128;
    initial_token > 0
        && initial_quote > 0
        && current_token > 0
        && current_quote * initial_token * 10_000
            >= initial_quote * current_token * promotion_multiple_bps as u128
}

fn is_generic_candidate(request: &MintWatchRequest) -> bool {
    if request.is_mayhem_mode {
        return false;
    }
    let uri = request.uri.to_ascii_lowercase();
    ["ipfs.io", "gateway.irys.xyz", "storage.googleapis.com"]
        .iter()
        .any(|host| uri.contains(host))
}

fn is_control_sample(mint: &str, percent: u8) -> bool {
    if percent == 0 {
        return false;
    }
    let hash = mint
        .as_bytes()
        .iter()
        .fold(0xcbf29ce484222325_u64, |hash, byte| {
            (hash ^ u64::from(*byte)).wrapping_mul(0x100000001b3)
        });
    hash % 100 < u64::from(percent)
}

fn take_request_id(next_request_id: &mut u64) -> u64 {
    let request_id = *next_request_id;
    *next_request_id = next_request_id.saturating_add(1);
    request_id
}

async fn send_json<S>(writer: &mut S, value: Value) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    writer
        .send(Message::Text(value.to_string().into()))
        .await
        .map_err(anyhow::Error::from)
}

fn subscription_request(
    request_id: u64,
    account: &str,
    commitment: &str,
    mode: StreamMode,
) -> Value {
    match mode {
        StreamMode::Transactions => json!({
            "jsonrpc": "2.0", "id": request_id, "method": "transactionSubscribe",
            "params": [{"vote": false, "failed": false, "accountInclude": [account]}, {
                "commitment": commitment, "encoding": "base64", "transactionDetails": "full",
                "showRewards": false, "maxSupportedTransactionVersion": 0
            }]
        }),
        StreamMode::Logs => json!({
            "jsonrpc": "2.0", "id": request_id, "method": "logsSubscribe",
            "params": [{"mentions": [account]}, {"commitment": commitment}]
        }),
    }
}

fn account_subscription_request(request_id: u64, account: &str, commitment: &str) -> Value {
    json!({
        "jsonrpc": "2.0", "id": request_id, "method": "accountSubscribe",
        "params": [account, {"commitment": commitment, "encoding": "base64"}]
    })
}

fn unsubscribe_request(request_id: u64, subscription_id: u64, mode: StreamMode) -> Value {
    let method = match mode {
        StreamMode::Transactions => "transactionUnsubscribe",
        StreamMode::Logs => "logsUnsubscribe",
    };
    json!({"jsonrpc": "2.0", "id": request_id, "method": method, "params": [subscription_id]})
}

fn account_unsubscribe_request(request_id: u64, subscription_id: u64) -> Value {
    json!({"jsonrpc": "2.0", "id": request_id, "method": "accountUnsubscribe", "params": [subscription_id]})
}

#[cfg(test)]
pub fn subscription_requests(
    subscription_accounts: &[String],
    commitment: &str,
    mode: StreamMode,
) -> Vec<Value> {
    subscription_accounts
        .iter()
        .enumerate()
        .map(|(index, account)| {
            subscription_request(FIRST_REQUEST_ID + index as u64, account, commitment, mode)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::{
        account_subscription_request, account_unsubscribe_request, is_control_sample,
        subscription_request, subscription_requests, unsubscribe_request,
    };
    use crate::config::StreamMode;

    #[test]
    fn transaction_request_filters_one_account_and_keeps_full_data() {
        let request = subscription_request(7, "mint", "confirmed", StreamMode::Transactions);
        assert_eq!(request["method"], "transactionSubscribe");
        assert_eq!(request["params"][0]["accountInclude"][0], "mint");
        assert_eq!(request["params"][1]["transactionDetails"], "full");
    }

    #[test]
    fn free_mode_uses_standard_log_subscriptions() {
        let requests = subscription_requests(
            &["mint-a".to_owned(), "mint-b".to_owned()],
            "confirmed",
            StreamMode::Logs,
        );
        assert_eq!(requests[0]["method"], "logsSubscribe");
        assert_eq!(requests[1]["params"][0]["mentions"][0], "mint-b");
    }

    #[test]
    fn compact_curve_requests_use_account_subscription() {
        let request = account_subscription_request(8, "curve", "confirmed");
        assert_eq!(request["method"], "accountSubscribe");
        assert_eq!(request["params"][0], "curve");
        assert_eq!(request["params"][1]["encoding"], "base64");
        assert_eq!(
            account_unsubscribe_request(9, 42)["method"],
            "accountUnsubscribe"
        );
    }

    #[test]
    fn unsubscribe_matches_stream_mode() {
        assert_eq!(
            unsubscribe_request(9, 42, StreamMode::Logs)["method"],
            "logsUnsubscribe"
        );
        assert_eq!(
            unsubscribe_request(10, 43, StreamMode::Transactions)["method"],
            "transactionUnsubscribe"
        );
    }

    #[test]
    fn control_sampling_is_stable() {
        assert_eq!(
            is_control_sample("mint-a", 10),
            is_control_sample("mint-a", 10)
        );
        assert!(is_control_sample("anything", 100));
        assert!(!is_control_sample("anything", 0));
    }

    #[tokio::test]
    async fn send_record_respects_shutdown_under_full_backpressure() {
        use super::send_record;
        use crate::model::{CollectedRecord, RawCurveAccountUpdate};
        use tokio::sync::{mpsc, watch};

        let (event_tx, _event_rx) = mpsc::channel(1);
        let dummy = || {
            CollectedRecord::CurveAccount(RawCurveAccountUpdate {
                mint: "mint".into(),
                bonding_curve: "curve".into(),
                slot: 1,
                observed_at_ms: 1,
                lamports: 1,
                owner: "owner".into(),
                account_data: Vec::new(),
            })
        };
        event_tx.send(dummy()).await.unwrap();

        let (shutdown_tx, mut shutdown_rx) = watch::channel(false);
        let send_task =
            tokio::spawn(async move { send_record(&event_tx, dummy(), &mut shutdown_rx).await });
        tokio::task::yield_now().await;
        shutdown_tx.send(true).unwrap();

        let continued = send_task.await.unwrap().unwrap();
        assert!(!continued);
    }
}
