//! Live stream wake-ups over PostgreSQL LISTEN/NOTIFY (docs/websocket.md).
//!
//! One `StreamHub` per engine process owns a single dedicated listener
//! connection (its own one-connection pool, outside the request pool) on
//! channel `anga_stream`, which the `run_stream_notify` trigger
//! (database/stream_notify.sql) signals on commit. WebSocket clients subscribe
//! to a run and get a coalescing `Notify` permit; they never queue
//! notifications, so a slow client cannot hold up the others.
//!
//! Correctness rules shared with engines/python/src/anga_python/stream_live.py:
//!
//! - a client subscribes before its first read; a wake-up that arrives while
//!   it reads leaves a stored permit, so a commit between the history drain
//!   and the first wait still wakes it;
//! - a wake-up is only a hint: rows are always re-read by cursor;
//! - when the listener connects or reconnects (exponential backoff), every
//!   subscriber is woken, because notifications sent while it was not
//!   listening are lost;
//! - a slow safety poll re-reads even without a wake-up.

use crate::{close_ws, get_run_row, send_ws_frame, stream_batch};
use axum::{
    Extension, Json,
    extract::{
        Path, Query, State,
        ws::{Message, WebSocket, WebSocketUpgrade},
    },
    response::Response,
};
use serde_json::{Value, json};
use sqlx::postgres::{PgConnectOptions, PgListener, PgPool, PgPoolOptions};
use std::collections::HashMap;
use std::env;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::Notify;

const CHANNEL: &str = "anga_stream";
const APPLICATION_NAME: &str = "anga-stream-listener";
const SAFETY_POLL: Duration = Duration::from_secs(5);
const BACKOFF_START: Duration = Duration::from_millis(100);
const BACKOFF_MAX: Duration = Duration::from_secs(5);

type Subscribers = HashMap<String, HashMap<u64, Arc<Notify>>>;

pub struct StreamHub {
    subscribers: Mutex<Subscribers>,
    next_id: AtomicU64,
    listening: AtomicBool,
    /// Test-only delay between the history drain and the first wait, used by
    /// engines/python/stream_checks.py to commit inside that window.
    drain_pause: Duration,
}

pub struct Subscription {
    hub: Arc<StreamHub>,
    run: String,
    id: u64,
    notify: Arc<Notify>,
}

impl Subscription {
    pub async fn woken(&self) {
        self.notify.notified().await;
    }
}

impl Drop for Subscription {
    fn drop(&mut self) {
        let mut subscribers = self.hub.lock();
        if let Some(entries) = subscribers.get_mut(&self.run) {
            entries.remove(&self.id);
            if entries.is_empty() {
                subscribers.remove(&self.run);
            }
        }
    }
}

impl StreamHub {
    pub fn new() -> Arc<Self> {
        let pause = env::var("ANGA_STREAM_TEST_DRAIN_PAUSE_MS")
            .ok()
            .and_then(|value| value.parse::<u64>().ok())
            .unwrap_or(0);
        Arc::new(Self {
            subscribers: Mutex::new(HashMap::new()),
            next_id: AtomicU64::new(0),
            listening: AtomicBool::new(false),
            drain_pause: Duration::from_millis(pause),
        })
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Subscribers> {
        self.subscribers
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    pub fn subscribe(self: &Arc<Self>, run: &str) -> Subscription {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let notify = Arc::new(Notify::new());
        self.lock()
            .entry(run.to_string())
            .or_default()
            .insert(id, notify.clone());
        Subscription {
            hub: self.clone(),
            run: run.to_string(),
            id,
            notify,
        }
    }

    fn subscriber_count(&self) -> usize {
        self.lock().values().map(HashMap::len).sum()
    }

    fn wake(&self, run: &str) {
        if let Some(entries) = self.lock().get(run) {
            for notify in entries.values() {
                notify.notify_one();
            }
        }
    }

    fn wake_all(&self) {
        for entries in self.lock().values() {
            for notify in entries.values() {
                notify.notify_one();
            }
        }
    }

    /// Runs the shared listener until the process exits.
    pub fn spawn_listener(self: &Arc<Self>, url: String) {
        let hub = self.clone();
        tokio::spawn(async move {
            let mut delay = BACKOFF_START;
            loop {
                if let Ok(mut listener) = connect_listener(&url).await {
                    delay = BACKOFF_START;
                    hub.listening.store(true, Ordering::Relaxed);
                    hub.wake_all();
                    // Ok(None) means the connection was lost; reconnect below.
                    while let Ok(Some(notification)) = listener.try_recv().await {
                        hub.wake(notification.payload());
                    }
                    hub.listening.store(false, Ordering::Relaxed);
                }
                hub.wake_all();
                tokio::time::sleep(delay).await;
                delay = (delay * 2).min(BACKOFF_MAX);
            }
        });
    }
}

async fn connect_listener(url: &str) -> Result<PgListener, sqlx::Error> {
    let options = url
        .parse::<PgConnectOptions>()?
        .application_name(APPLICATION_NAME);
    let pool = PgPoolOptions::new()
        .max_connections(1)
        .acquire_timeout(Duration::from_secs(5))
        .idle_timeout(None)
        .max_lifetime(None)
        .connect_with(options)
        .await?;
    let mut listener = PgListener::connect_with(&pool).await?;
    // Reconnection is ours (with backoff), so every reconnect wakes clients.
    listener.eager_reconnect(false);
    listener.ignore_pool_close_event(true);
    listener.listen(CHANNEL).await?;
    Ok(listener)
}

/// `GET /stream/subscribers`: live subscription count and listener state.
pub async fn subscribers(Extension(hub): Extension<Arc<StreamHub>>) -> Json<Value> {
    Json(json!({
        "version": 1,
        "subscribers": hub.subscriber_count(),
        "listening": hub.listening.load(Ordering::Relaxed),
    }))
}

pub async fn stream_ws(
    State(db): State<PgPool>,
    Extension(hub): Extension<Arc<StreamHub>>,
    Path(run): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    ws: WebSocketUpgrade,
) -> Response {
    ws.on_upgrade(move |socket| connection(socket, db, hub, run, query))
}

async fn connection(
    mut socket: WebSocket,
    db: PgPool,
    hub: Arc<StreamHub>,
    run: String,
    query: HashMap<String, String>,
) {
    let raw_after = query.get("after_seq").map_or("0", String::as_str);
    let Ok(after_seq) = raw_after.parse::<i32>() else {
        close_ws(&mut socket, 4400, "invalid after_seq").await;
        return;
    };
    if after_seq < 0 {
        close_ws(&mut socket, 4400, "invalid after_seq").await;
        return;
    }
    let exists = {
        let mut conn = match db.acquire().await {
            Ok(connection) => connection,
            Err(_) => {
                close_ws(&mut socket, 1011, "database unavailable").await;
                return;
            }
        };
        match get_run_row(&mut conn, &run).await {
            Ok(row) => row.is_some(),
            Err(_) => {
                close_ws(&mut socket, 1011, "database unavailable").await;
                return;
            }
        }
    };
    if !exists {
        close_ws(&mut socket, 4404, "run not found").await;
        return;
    }
    if !send_ws_frame(
        &mut socket,
        &json!({
            "version": 1,
            "run_id": run,
            "type": "ready",
            "after_seq": after_seq,
        }),
    )
    .await
    {
        return;
    }
    let subscription = hub.subscribe(&run);
    let mut cursor = after_seq;
    let mut drained = false;
    loop {
        let packet = match stream_batch(&db, &run, cursor, 100).await {
            Ok(value) => value,
            Err(_) => {
                close_ws(&mut socket, 1011, "database unavailable").await;
                return;
            }
        };
        if packet["entries"]
            .as_array()
            .is_some_and(|entries| !entries.is_empty())
        {
            cursor = packet["next_seq"].as_i64().unwrap_or(i64::from(cursor)) as i32;
            let frame = json!({
                "version": 1,
                "run_id": run,
                "type": "entries",
                "after_seq": packet["after_seq"],
                "next_seq": packet["next_seq"],
                "has_more": packet["has_more"],
                "entries": packet["entries"],
            });
            if !send_ws_frame(&mut socket, &frame).await {
                return;
            }
            if packet["has_more"].as_bool().unwrap_or(false) {
                continue;
            }
        }
        if !drained {
            drained = true;
            if !hub.drain_pause.is_zero() {
                tokio::time::sleep(hub.drain_pause).await;
            }
        }
        tokio::select! {
            incoming = socket.recv() => {
                match incoming {
                    Some(Ok(Message::Close(_)) | Err(_)) | None => return,
                    Some(Ok(Message::Text(text))) if text.as_str() == "ping" => {
                        let _ = socket.send(Message::Text("pong".into())).await;
                    }
                    _ => {}
                }
            }
            () = subscription.woken() => {}
            () = tokio::time::sleep(SAFETY_POLL) => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn wake_before_wait_is_not_lost() {
        let hub = StreamHub::new();
        let subscription = hub.subscribe("run-a");
        hub.wake("run-a");
        tokio::time::timeout(Duration::from_secs(1), subscription.woken())
            .await
            .expect("stored permit wakes the first wait");
    }

    #[tokio::test]
    async fn wake_targets_only_its_run_and_wake_all_reaches_everyone() {
        let hub = StreamHub::new();
        let first = hub.subscribe("run-a");
        let second = hub.subscribe("run-b");
        hub.wake("run-a");
        assert!(
            tokio::time::timeout(Duration::from_millis(50), second.woken())
                .await
                .is_err()
        );
        first.woken().await;
        hub.wake_all();
        first.woken().await;
        second.woken().await;
    }

    #[tokio::test]
    async fn dropping_a_subscription_removes_it() {
        let hub = StreamHub::new();
        let first = hub.subscribe("run-a");
        let second = hub.subscribe("run-a");
        assert_eq!(hub.subscriber_count(), 2);
        drop(first);
        assert_eq!(hub.subscriber_count(), 1);
        drop(second);
        assert_eq!(hub.subscriber_count(), 0);
        assert!(hub.lock().is_empty());
    }
}
