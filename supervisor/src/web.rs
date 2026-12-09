use std::collections::BTreeMap;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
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
use tokio::sync::Mutex;
use tokio::time::timeout;

use crate::ipc::{read_frame, write_frame, RpcRequest, RpcResponse};
use crate::supervise::log;

const MAX_BODY_BYTES: usize = 16 * 1024 * 1024;
const WEB_WORKER_TIMEOUT: Duration = Duration::from_secs(60);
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
}

#[derive(Clone)]
pub struct WebState {
    pub conns: Arc<Mutex<Vec<UnixStream>>>,
    pub public_dir: PathBuf,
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
    let connected = match state.conns.try_lock() {
        Ok(guard) => !guard.is_empty(),
        // A request is in flight, but the pool is non-empty.
        Err(_) => true,
    };

    let mut value = serde_json::to_value(&state.health).unwrap_or_default();
    value["web_worker_connected"] = serde_json::json!(connected);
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
    };

    match forward(&state, &rpc).await {
        Ok(response) => build_response(response),
        Err(error) => {
            log(format!("web bridge error for {method} {}: {error}", rpc.uri));
            text(
                StatusCode::BAD_GATEWAY,
                format!("web bridge error: {error}"),
            )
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
        // Pop an idle worker connection so concurrent HTTP requests can be served
        // by different warm PHP processes. The connection is returned to the pool
        // only after a complete response frame has been read.
        let idle = {
            let mut conns = state.conns.lock().await;
            conns.pop()
        };

        if let Some(mut stream) = idle {
            let result = async {
                write_frame(&mut stream, &payload).await?;
                let frame = timeout(WEB_WORKER_TIMEOUT, read_frame(&mut stream))
                    .await
                    .map_err(|_| anyhow::anyhow!("web worker response timed out"))??;
                let response: RpcResponse = serde_json::from_slice(&frame)?;
                Ok::<RpcResponse, anyhow::Error>(response)
            }
            .await;

            return match result {
                Ok(response) => {
                    state.conns.lock().await.push(stream);
                    Ok(response)
                }
                // The broken connection is dropped; its PHP worker reconnects.
                Err(error) => Err(error),
            };
        }

        if tokio::time::Instant::now() >= deadline {
            anyhow::bail!("no warm PHP web worker is connected");
        }

        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

fn build_response(response: RpcResponse) -> Response {
    if !response.ok {
        return text(
            StatusCode::BAD_GATEWAY,
            response
                .error
                .unwrap_or_else(|| "php web worker returned an error".to_string()),
        );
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
