use std::collections::BTreeMap;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::body::Body;
use axum::extract::State;
use axum::http::{HeaderMap, HeaderName, HeaderValue, Method, Request, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get};
use axum::{Json, Router};
use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine;
use serde::Serialize;
use tokio::net::UnixStream;
use tokio::sync::{Mutex, Notify};
use tokio::time::timeout;

use crate::ipc::{read_frame, write_frame, RpcRequest, RpcResponse};
use crate::supervise::log;

const MAX_BODY_BYTES: usize = 16 * 1024 * 1024;
const WEB_WORKER_TIMEOUT: Duration = Duration::from_secs(60);
/// How long a request waits for an idle warm PHP worker.
const CONNECT_WAIT: Duration = Duration::from_secs(10);

#[derive(Clone, Serialize)]
pub struct Health {
    pub status: &'static str,
    pub release: String,
    pub release_reused: bool,
    pub target_arch: String,
    pub php: String,
    pub queue_connection: String,
    pub queue_name: String,
    pub schedule_enabled: bool,
    pub web_max_requests: usize,
    pub web_mode: String,
}

/// Warm PHP web worker connections.
///
/// Each connection serves one request at a time. A request checks out an idle
/// connection and returns it only after a complete response frame, so a
/// broken or abandoned connection is dropped and its worker reconnects.
#[derive(Default)]
pub struct WorkerPool {
    idle: Mutex<Vec<UnixStream>>,
    available: Notify,
    connected: Arc<AtomicUsize>,
}

/// A checked-out connection. Dropping it closes the socket and updates the
/// connected count, including when the HTTP handler future is cancelled.
pub struct WorkerConn {
    stream: Option<UnixStream>,
    connected: Arc<AtomicUsize>,
}

impl Drop for WorkerConn {
    fn drop(&mut self) {
        if self.stream.is_some() {
            self.connected.fetch_sub(1, Ordering::SeqCst);
        }
    }
}

impl WorkerPool {
    pub fn new() -> Self {
        Self::default()
    }

    /// Register a newly connected worker and return the connected count.
    pub async fn add(&self, stream: UnixStream) -> usize {
        let connected = self.connected.fetch_add(1, Ordering::SeqCst) + 1;
        self.idle.lock().await.push(stream);
        self.available.notify_one();
        connected
    }

    pub fn connected(&self) -> usize {
        self.connected.load(Ordering::SeqCst)
    }

    async fn checkout(&self, deadline: tokio::time::Instant) -> Option<WorkerConn> {
        loop {
            if let Some(stream) = self.idle.lock().await.pop() {
                return Some(WorkerConn {
                    stream: Some(stream),
                    connected: self.connected.clone(),
                });
            }

            // `notify_one` stores a permit when nobody waits, so a connection
            // returned between the pop above and this wait is not missed.
            if tokio::time::timeout_at(deadline, self.available.notified())
                .await
                .is_err()
            {
                return None;
            }
        }
    }

    async fn checkin(&self, mut conn: WorkerConn) {
        if let Some(stream) = conn.stream.take() {
            self.idle.lock().await.push(stream);
            self.available.notify_one();
        }
    }
}

#[derive(Clone)]
pub struct WebState {
    pub pool: Arc<WorkerPool>,
    pub public_dir: PathBuf,
    pub mode_file: PathBuf,
    pub next_id: Arc<AtomicU64>,
    pub health: Health,
}

pub fn router(state: WebState) -> Router {
    Router::new()
        .route("/healthz", get(health))
        .fallback(any(dispatch))
        .with_state(state)
}

async fn health(State(state): State<WebState>) -> Json<serde_json::Value> {
    // Busy workers are checked out of the idle list but still connected.
    let connected = state.pool.connected() > 0;

    let resolved_mode = std::fs::read_to_string(&state.mode_file)
        .ok()
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| "unknown".to_string());

    let mut value = serde_json::to_value(&state.health).unwrap_or_default();
    value["web_worker_connected"] = serde_json::json!(connected);
    value["web_mode_resolved"] = serde_json::json!(resolved_mode);
    Json(value)
}

async fn dispatch(State(state): State<WebState>, request: Request<Body>) -> Response {
    let method = request.method().clone();
    let path_and_query = request
        .uri()
        .path_and_query()
        .map(|value| value.as_str().to_string())
        .unwrap_or_else(|| request.uri().path().to_string());

    if method == Method::GET {
        if let Some(response) = serve_static(&state, request.uri().path()).await {
            return response;
        }
    }

    let headers = collect_headers(request.headers());
    let client_ip = headers
        .get("x-forwarded-for")
        .and_then(|values| values.first())
        .and_then(|value| value.split(',').next())
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .or_else(|| {
            headers
                .get("x-real-ip")
                .and_then(|values| values.first())
                .map(|value| value.trim().to_string())
        });
    let scheme = headers
        .get("x-forwarded-proto")
        .and_then(|values| values.first())
        .and_then(|value| value.split(',').next())
        .map(|value| value.trim().to_ascii_lowercase())
        .filter(|value| value == "http" || value == "https");

    let body_bytes = match axum::body::to_bytes(request.into_body(), MAX_BODY_BYTES).await {
        Ok(bytes) => bytes,
        Err(_) => return text(StatusCode::PAYLOAD_TOO_LARGE, "request body too large"),
    };

    let id = state.next_id.fetch_add(1, Ordering::SeqCst);

    let rpc = RpcRequest {
        id,
        op: "http".to_string(),
        method: method.as_str().to_string(),
        uri: path_and_query,
        headers,
        body: BASE64.encode(&body_bytes),
        client_ip: Some(client_ip.unwrap_or_else(|| "127.0.0.1".to_string())),
        scheme: Some(scheme.unwrap_or_else(|| "http".to_string())),
    };

    match forward(&state, &rpc).await {
        Ok(response) => build_response(response),
        Err(error) => {
            log(format!(
                "web bridge error for {method} {}: {error}",
                rpc.uri
            ));
            text(StatusCode::BAD_GATEWAY, BAD_GATEWAY_BODY)
        }
    }
}

fn collect_headers(headers: &HeaderMap) -> BTreeMap<String, Vec<String>> {
    let mut collected: BTreeMap<String, Vec<String>> = BTreeMap::new();

    for (name, value) in headers.iter() {
        if let Ok(value) = value.to_str() {
            collected
                .entry(name.as_str().to_string())
                .or_default()
                .push(value.to_string());
        }
    }

    collected
}

async fn forward(state: &WebState, rpc: &RpcRequest) -> anyhow::Result<RpcResponse> {
    let payload = serde_json::to_vec(rpc)?;
    let deadline = tokio::time::Instant::now() + CONNECT_WAIT;

    loop {
        let Some(mut conn) = state.pool.checkout(deadline).await else {
            anyhow::bail!("no warm PHP web worker became available");
        };
        let stream = conn
            .stream
            .as_mut()
            .expect("checked-out connection has a stream");

        // A failed write means PHP never received a complete frame (for example
        // the worker was recycled while idle), so another worker can take it.
        if let Err(error) = write_frame(stream, &payload).await {
            log(format!(
                "web: dropping stale PHP worker connection: {error}"
            ));
            continue;
        }

        let frame = timeout(WEB_WORKER_TIMEOUT, read_frame(stream))
            .await
            .map_err(|_| anyhow::anyhow!("web worker response timed out"))??;
        let response: RpcResponse = serde_json::from_slice(&frame)?;

        if response.id.is_some_and(|id| id != rpc.id) {
            anyhow::bail!(
                "web worker answered request {:?} instead of {}",
                response.id,
                rpc.id
            );
        }

        if response.retiring {
            log(format!(
                "web: PHP worker is retiring after request {} (WEB_MAX_REQUESTS reached)",
                rpc.id
            ));
            // Do not check the connection back in: the worker exits after the
            // response was written and the supervisor starts a fresh one.
            return Ok(response);
        }

        state.pool.checkin(conn).await;
        return Ok(response);
    }
}

/// Body for bridge failures. Details such as PHP exception messages are logged,
/// never sent to the client.
const BAD_GATEWAY_BODY: &str = "Bad Gateway";

fn build_response(response: RpcResponse) -> Response {
    if !response.ok {
        log(format!(
            "php web worker error for request {:?}: {}",
            response.id,
            response.error.as_deref().unwrap_or("unknown error")
        ));
        return text(StatusCode::BAD_GATEWAY, BAD_GATEWAY_BODY);
    }

    let status = response
        .status
        .and_then(|code| StatusCode::from_u16(code).ok())
        .unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);

    let body = response
        .body
        .as_deref()
        .and_then(|encoded| BASE64.decode(encoded).ok())
        .unwrap_or_default();

    let mut builder = Response::builder().status(status);

    for (name, values) in response.headers {
        let header_name = match HeaderName::from_bytes(name.as_bytes()) {
            Ok(name) => name,
            Err(_) => continue,
        };

        if matches!(
            header_name.as_str(),
            "content-length" | "connection" | "transfer-encoding"
        ) {
            continue;
        }

        for value in values {
            if let Ok(header_value) = HeaderValue::from_str(&value) {
                builder = builder.header(header_name.clone(), header_value);
            }
        }
    }

    builder
        .body(Body::from(body))
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
}

async fn serve_static(state: &WebState, request_path: &str) -> Option<Response> {
    if !request_path.starts_with("/assets/") {
        return None;
    }

    let relative = request_path.trim_start_matches('/');
    let mut resolved = state.public_dir.clone();

    for component in Path::new(relative).components() {
        match component {
            Component::Normal(segment) => resolved.push(segment),
            _ => return Some(text(StatusCode::BAD_REQUEST, "invalid asset path")),
        }
    }

    if !resolved.is_file() {
        return None;
    }

    let data = tokio::fs::read(&resolved).await.ok()?;
    let content_type = content_type_for(&resolved);

    Some(
        Response::builder()
            .status(StatusCode::OK)
            .header(axum::http::header::CONTENT_TYPE, content_type)
            .body(Body::from(data))
            .ok()?,
    )
}

fn content_type_for(path: &Path) -> &'static str {
    match path.extension().and_then(|ext| ext.to_str()) {
        Some("css") => "text/css; charset=utf-8",
        Some("js") => "text/javascript; charset=utf-8",
        Some("json") => "application/json; charset=utf-8",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("ico") => "image/x-icon",
        Some("woff2") => "font/woff2",
        Some("html") => "text/html; charset=utf-8",
        _ => "application/octet-stream",
    }
}

fn text(status: StatusCode, message: impl Into<String>) -> Response {
    (status, message.into()).into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(pool: Arc<WorkerPool>) -> WebState {
        WebState {
            pool,
            public_dir: PathBuf::from("/nonexistent"),
            mode_file: PathBuf::new(),
            next_id: Arc::new(AtomicU64::new(1)),
            health: Health {
                status: "ok",
                release: String::new(),
                release_reused: false,
                target_arch: String::new(),
                php: String::new(),
                queue_connection: String::new(),
                queue_name: String::new(),
                schedule_enabled: false,
                web_max_requests: 500,
                web_mode: "auto".to_string(),
            },
        }
    }

    fn request(id: u64) -> RpcRequest {
        RpcRequest {
            id,
            op: "http".to_string(),
            method: "GET".to_string(),
            uri: "/".to_string(),
            headers: BTreeMap::new(),
            body: String::new(),
            client_ip: None,
            scheme: None,
        }
    }

    /// Answer one request per frame, echoing its id, after an optional delay.
    fn fake_worker(mut stream: UnixStream, delay: Duration) {
        tokio::spawn(async move {
            while let Ok(frame) = read_frame(&mut stream).await {
                let request: RpcRequest = serde_json::from_slice(&frame).unwrap();
                tokio::time::sleep(delay).await;
                let response = serde_json::json!({"id": request.id, "ok": true, "status": 200});
                if write_frame(&mut stream, &serde_json::to_vec(&response).unwrap())
                    .await
                    .is_err()
                {
                    break;
                }
            }
        });
    }

    #[tokio::test]
    async fn worker_errors_are_logged_but_not_sent_to_the_client() {
        let response = build_response(RpcResponse {
            id: Some(1),
            ok: false,
            status: None,
            headers: BTreeMap::new(),
            body: None,
            error: Some("PDOException: SQLSTATE[HY000] secret-host".to_string()),
            retiring: false,
        });

        assert_eq!(response.status(), StatusCode::BAD_GATEWAY);
        let body = axum::body::to_bytes(response.into_body(), 1024).await.unwrap();
        assert_eq!(&body[..], BAD_GATEWAY_BODY.as_bytes());
    }

    #[tokio::test]
    async fn skips_a_connection_whose_worker_has_exited() {
        let pool = Arc::new(WorkerPool::new());
        let (live, live_peer) = UnixStream::pair().unwrap();
        fake_worker(live_peer, Duration::ZERO);
        pool.add(live).await;
        let (stale, stale_peer) = UnixStream::pair().unwrap();
        drop(stale_peer);
        pool.add(stale).await;

        let response = forward(&state(pool.clone()), &request(7)).await.unwrap();

        assert_eq!(response.id, Some(7));
        assert_eq!(pool.connected(), 1);
    }

    #[tokio::test]
    async fn busy_workers_count_as_connected_and_queue_requests() {
        let pool = Arc::new(WorkerPool::new());
        let (stream, peer) = UnixStream::pair().unwrap();
        fake_worker(peer, Duration::from_millis(200));
        pool.add(stream).await;
        let web = state(pool.clone());

        let first = tokio::spawn({
            let web = web.clone();
            async move { forward(&web, &request(1)).await }
        });
        tokio::time::sleep(Duration::from_millis(50)).await;
        assert_eq!(pool.connected(), 1, "a busy worker is still connected");

        let second = forward(&web, &request(2)).await.unwrap();

        assert_eq!(first.await.unwrap().unwrap().id, Some(1));
        assert_eq!(second.id, Some(2));
    }

    #[tokio::test]
    async fn cancelled_requests_drop_their_connection() {
        let pool = Arc::new(WorkerPool::new());
        let (stream, peer) = UnixStream::pair().unwrap();
        fake_worker(peer, Duration::from_secs(5));
        pool.add(stream).await;

        let result = timeout(
            Duration::from_millis(50),
            forward(&state(pool.clone()), &request(1)),
        )
        .await;

        assert!(result.is_err());
        assert_eq!(pool.connected(), 0);
    }
}
