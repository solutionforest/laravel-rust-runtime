//! Optional Rust -> FastCGI -> PHP-FPM web mode.
//!
//! Rust remains the only public HTTP entry point. Requests are translated to
//! FastCGI records on a private Unix socket served by a supervised PHP-FPM
//! process. This mode is aimed at PHP applications that are not Laravel (for
//! example WordPress): PHP executes a real per-request script with a normal
//! SAPI, while Rust handles routing, static files and process supervision.

use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::body::Body;
use axum::extract::{ConnectInfo, State};
use axum::http::{HeaderMap, HeaderName, HeaderValue, Method, Request, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get};
use axum::{Json, Router};
use serde::Serialize;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::time::timeout;

use crate::supervise::log;

const MAX_BODY_BYTES: usize = 32 * 1024 * 1024;
const FASTCGI_TIMEOUT: Duration = Duration::from_secs(120);
const MAX_RECORD_CONTENT: usize = 60_000;

const FCGI_VERSION: u8 = 1;
const FCGI_BEGIN_REQUEST: u8 = 1;
const FCGI_END_REQUEST: u8 = 3;
const FCGI_PARAMS: u8 = 4;
const FCGI_STDIN: u8 = 5;
const FCGI_STDOUT: u8 = 6;
const FCGI_STDERR: u8 = 7;
const FCGI_RESPONDER: u16 = 1;

#[derive(Clone, Serialize)]
pub struct Health {
    pub status: &'static str,
    pub web_kind: &'static str,
    pub fpm_socket: String,
    pub docroot: String,
}

#[derive(Clone)]
pub struct FastCgiState {
    pub socket: PathBuf,
    pub docroot: PathBuf,
    pub trust_forwarded: bool,
    pub next_id: Arc<AtomicU64>,
    pub health: Health,
}

pub fn router(state: FastCgiState) -> Router {
    Router::new()
        .route("/healthz", get(health))
        .route("/up", get(up))
        .fallback(any(dispatch))
        .with_state(state)
}

async fn health(State(state): State<FastCgiState>) -> Json<serde_json::Value> {
    let ready = state.socket.exists();
    let mut value = serde_json::to_value(&state.health).unwrap_or_default();
    value["fpm_ready"] = serde_json::json!(ready);
    Json(value)
}

async fn up() -> &'static str {
    "OK"
}

enum Resolved {
    Static(PathBuf),
    Php {
        script: PathBuf,
        script_name: String,
    },
    FrontController,
    Redirect(String),
    Forbidden,
    NotFound,
}

async fn dispatch(
    State(state): State<FastCgiState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    request: Request<Body>,
) -> Response {
    let method = request.method().clone();
    let path = request.uri().path().to_string();
    let query = request.uri().query().unwrap_or("").to_string();
    let request_uri = request
        .uri()
        .path_and_query()
        .map(|value| value.as_str().to_string())
        .unwrap_or_else(|| path.clone());
    let headers = collect_headers(request.headers());
    let (client_ip, scheme) = crate::forwarded::client_info(
        request.headers(),
        peer.map(|info| info.0),
        state.trust_forwarded,
    );

    let resolved = resolve(&state.docroot, &path, &query);

    if method == Method::GET || method == Method::HEAD {
        match resolved {
            Resolved::Static(file) => return serve_static(&file, method == Method::HEAD).await,
            Resolved::Redirect(location) => return redirect(&location),
            Resolved::Forbidden => return text(StatusCode::FORBIDDEN, "Forbidden"),
            Resolved::NotFound => return text(StatusCode::NOT_FOUND, "Not Found"),
            Resolved::Php { .. } | Resolved::FrontController => {}
        }
    }

    let (script, script_name) = match resolve(&state.docroot, &path, &query) {
        Resolved::Php {
            script,
            script_name,
        } => (script, script_name),
        Resolved::FrontController => {
            let script = state.docroot.join("index.php");
            if !script.is_file() {
                return text(StatusCode::NOT_FOUND, "index.php not found");
            }
            (script, "/index.php".to_string())
        }
        Resolved::Forbidden => return text(StatusCode::FORBIDDEN, "Forbidden"),
        Resolved::NotFound => return text(StatusCode::NOT_FOUND, "Not Found"),
        Resolved::Redirect(location) => return redirect(&location),
        Resolved::Static(_) => {
            if method == Method::GET || method == Method::HEAD {
                return text(StatusCode::NOT_FOUND, "Not Found");
            }
            let script = state.docroot.join("index.php");
            (script, "/index.php".to_string())
        }
    };

    let body = match axum::body::to_bytes(request.into_body(), MAX_BODY_BYTES).await {
        Ok(bytes) => bytes,
        Err(_) => return text(StatusCode::PAYLOAD_TOO_LARGE, "request body too large"),
    };

    let id = state.next_id.fetch_add(1, Ordering::SeqCst);
    let params = build_params(
        &state,
        &script,
        &script_name,
        &method,
        &request_uri,
        &query,
        &headers,
        &client_ip,
        &scheme,
        body.len(),
    );

    match timeout(
        FASTCGI_TIMEOUT,
        fastcgi_request(&state.socket, &params, &body),
    )
    .await
    {
        Ok(Ok(response)) => build_response(response),
        Ok(Err(error)) => {
            log(format!(
                "fastcgi error for {method} {request_uri} (id {id}): {error}"
            ));
            text(StatusCode::BAD_GATEWAY, "Bad Gateway")
        }
        Err(_) => {
            log(format!(
                "fastcgi timeout for {method} {request_uri} (id {id})"
            ));
            text(StatusCode::GATEWAY_TIMEOUT, "Gateway Timeout")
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

fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut output = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            let hex = std::str::from_utf8(&bytes[index + 1..index + 3]).ok();
            if let Some(value) = hex.and_then(|hex| u8::from_str_radix(hex, 16).ok()) {
                output.push(value);
                index += 3;
                continue;
            }
        }
        output.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&output).into_owned()
}

fn resolve(docroot: &Path, uri_path: &str, query: &str) -> Resolved {
    let decoded = percent_decode(uri_path);

    if decoded.contains('\0') {
        return Resolved::NotFound;
    }

    let mut segments: Vec<String> = Vec::new();
    for component in Path::new(decoded.trim_start_matches('/')).components() {
        match component {
            Component::Normal(segment) => {
                let segment = segment.to_string_lossy().into_owned();
                // Dotfiles (.git, .env, .htaccess, ...) are never served or run;
                // `.well-known` stays public for ACME and similar protocols.
                if segment.starts_with('.') && segment != ".well-known" {
                    return Resolved::Forbidden;
                }
                segments.push(segment);
            }
            Component::CurDir => {}
            _ => return Resolved::Forbidden,
        }
    }

    let relative = segments.join("/");
    let candidate = docroot.join(&relative);
    let canonical_root = std::fs::canonicalize(docroot).unwrap_or_else(|_| docroot.to_path_buf());

    // Symlinks must not lead outside the document root.
    if let Ok(canonical) = std::fs::canonicalize(&candidate) {
        if !canonical.starts_with(&canonical_root) {
            return Resolved::Forbidden;
        }
    }

    if candidate.is_dir() {
        if !uri_path.ends_with('/') {
            // Build the target from the normalized path, so `//host` style input
            // cannot become a protocol-relative redirect to another site.
            let path = if relative.is_empty() {
                "/".to_string()
            } else {
                format!("/{relative}/")
            };
            let location = if query.is_empty() {
                path
            } else {
                format!("{path}?{query}")
            };
            return Resolved::Redirect(location);
        }

        let index_php = candidate.join("index.php");
        if index_php.is_file() {
            let script_name = if relative.is_empty() {
                "/index.php".to_string()
            } else {
                format!("/{}/index.php", relative.trim_end_matches('/'))
            };
            return Resolved::Php {
                script: index_php,
                script_name,
            };
        }

        let index_html = candidate.join("index.html");
        if index_html.is_file() {
            return Resolved::Static(index_html);
        }

        return Resolved::NotFound;
    }

    if candidate.is_file() {
        let canonical = std::fs::canonicalize(&candidate).unwrap_or_else(|_| candidate.clone());
        if !canonical.starts_with(&canonical_root) {
            return Resolved::Forbidden;
        }
        if candidate.extension().and_then(|value| value.to_str()) == Some("php") {
            if relative.starts_with("wp-content/uploads/") {
                return Resolved::Forbidden;
            }
            return Resolved::Php {
                script: canonical,
                script_name: format!("/{relative}"),
            };
        }
        return Resolved::Static(canonical);
    }

    if relative.starts_with("wp-content/uploads/") || relative.ends_with(".php") {
        return Resolved::NotFound;
    }

    Resolved::FrontController
}

async fn serve_static(file: &Path, head: bool) -> Response {
    let data = match tokio::fs::read(file).await {
        Ok(data) => data,
        Err(_) => return text(StatusCode::NOT_FOUND, "Not Found"),
    };
    let content_type = content_type_for(file);
    let body = if head {
        Body::empty()
    } else {
        Body::from(data)
    };
    Response::builder()
        .status(StatusCode::OK)
        .header(axum::http::header::CONTENT_TYPE, content_type)
        .body(body)
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
}

fn content_type_for(path: &Path) -> &'static str {
    match path
        .extension()
        .and_then(|ext| ext.to_str())
        .map(|ext| ext.to_ascii_lowercase())
    {
        Some(ext) if ext == "css" => "text/css; charset=utf-8",
        Some(ext) if ext == "js" || ext == "mjs" => "text/javascript; charset=utf-8",
        Some(ext) if ext == "json" => "application/json; charset=utf-8",
        Some(ext) if ext == "svg" => "image/svg+xml",
        Some(ext) if ext == "png" => "image/png",
        Some(ext) if ext == "jpg" || ext == "jpeg" => "image/jpeg",
        Some(ext) if ext == "gif" => "image/gif",
        Some(ext) if ext == "webp" => "image/webp",
        Some(ext) if ext == "avif" => "image/avif",
        Some(ext) if ext == "ico" => "image/x-icon",
        Some(ext) if ext == "woff" => "font/woff",
        Some(ext) if ext == "woff2" => "font/woff2",
        Some(ext) if ext == "ttf" => "font/ttf",
        Some(ext) if ext == "otf" => "font/otf",
        Some(ext) if ext == "map" => "application/json",
        Some(ext) if ext == "html" || ext == "htm" => "text/html; charset=utf-8",
        Some(ext) if ext == "txt" => "text/plain; charset=utf-8",
        Some(ext) if ext == "xml" => "application/xml; charset=utf-8",
        Some(ext) if ext == "pdf" => "application/pdf",
        Some(ext) if ext == "mp4" => "video/mp4",
        _ => "application/octet-stream",
    }
}

#[allow(clippy::too_many_arguments)]
fn build_params(
    state: &FastCgiState,
    script: &Path,
    script_name: &str,
    method: &Method,
    request_uri: &str,
    query: &str,
    headers: &BTreeMap<String, Vec<String>>,
    client_ip: &str,
    scheme: &str,
    body_length: usize,
) -> Vec<(String, String)> {
    let host = headers
        .get("host")
        .and_then(|values| values.first())
        .cloned()
        .unwrap_or_else(|| "localhost".to_string());
    let (server_name, server_port) = match host.rsplit_once(':') {
        Some((name, port)) if !name.contains(':') => (name.to_string(), port.to_string()),
        _ => (
            host.clone(),
            if scheme == "https" { "443" } else { "80" }.to_string(),
        ),
    };

    let mut params: Vec<(String, String)> = vec![
        ("GATEWAY_INTERFACE".into(), "CGI/1.1".into()),
        ("SERVER_PROTOCOL".into(), "HTTP/1.1".into()),
        ("SERVER_SOFTWARE".into(), "laravel-rust-fastcgi".into()),
        ("REQUEST_METHOD".into(), method.as_str().into()),
        ("REQUEST_URI".into(), request_uri.into()),
        ("QUERY_STRING".into(), query.into()),
        ("SCRIPT_FILENAME".into(), script.display().to_string()),
        ("SCRIPT_NAME".into(), script_name.into()),
        ("PHP_SELF".into(), script_name.into()),
        ("DOCUMENT_ROOT".into(), state.docroot.display().to_string()),
        ("SERVER_NAME".into(), server_name),
        ("SERVER_PORT".into(), server_port),
        ("REMOTE_ADDR".into(), client_ip.into()),
        ("REMOTE_PORT".into(), "0".into()),
        ("REQUEST_SCHEME".into(), scheme.into()),
        (
            "HTTPS".into(),
            if scheme == "https" { "on" } else { "off" }.into(),
        ),
        ("REDIRECT_STATUS".into(), "200".into()),
        ("CONTENT_LENGTH".into(), body_length.to_string()),
        ("HTTP_HOST".to_string(), host),
    ];

    let skip = [
        "host",
        "content-length",
        "connection",
        "keep-alive",
        "proxy-connection",
        "transfer-encoding",
        "upgrade",
        "te",
        "trailer",
    ];

    for (name, values) in headers {
        let lower = name.to_ascii_lowercase();
        // `Proxy` would become HTTP_PROXY (httpoxy), and names with `_` would
        // collide with dash-separated ones (`X_Forwarded_For` vs
        // `X-Forwarded-For`) once mapped to CGI variables. Nginx drops both.
        if skip.contains(&lower.as_str()) || lower == "proxy" || lower.contains('_') {
            continue;
        }
        if lower == "content-type" {
            if let Some(value) = values.first() {
                params.push(("CONTENT_TYPE".into(), value.clone()));
            }
            continue;
        }
        let key = format!("HTTP_{}", lower.to_ascii_uppercase().replace('-', "_"));
        let joined = if lower == "cookie" {
            values.join("; ")
        } else {
            values.join(", ")
        };
        params.push((key, joined));
    }

    params
}

async fn fastcgi_request(
    socket: &Path,
    params: &[(String, String)],
    body: &[u8],
) -> std::io::Result<FastCgiResponse> {
    let mut stream = UnixStream::connect(socket).await?;
    let request_id: u16 = 1;

    let mut begin = [0u8; 8];
    begin[0] = (FCGI_RESPONDER >> 8) as u8;
    begin[1] = (FCGI_RESPONDER & 0xff) as u8;
    write_record(&mut stream, FCGI_BEGIN_REQUEST, request_id, &begin).await?;

    let encoded = encode_params(params);
    for chunk in encoded.chunks(MAX_RECORD_CONTENT) {
        write_record(&mut stream, FCGI_PARAMS, request_id, chunk).await?;
    }
    write_record(&mut stream, FCGI_PARAMS, request_id, &[]).await?;

    for chunk in body.chunks(MAX_RECORD_CONTENT) {
        write_record(&mut stream, FCGI_STDIN, request_id, chunk).await?;
    }
    write_record(&mut stream, FCGI_STDIN, request_id, &[]).await?;
    stream.flush().await?;

    let mut stdout = Vec::new();
    let mut stderr = Vec::new();

    loop {
        let Some((kind, _id, content)) = read_record(&mut stream).await? else {
            break;
        };
        match kind {
            FCGI_STDOUT => stdout.extend_from_slice(&content),
            FCGI_STDERR => stderr.extend_from_slice(&content),
            FCGI_END_REQUEST => break,
            _ => {}
        }
    }

    if !stderr.is_empty() {
        let message = String::from_utf8_lossy(&stderr);
        log(format!("fastcgi stderr: {}", truncate(&message, 2000)));
    }

    parse_cgi_response(stdout)
}

async fn write_record<W: AsyncWriteExt + Unpin>(
    stream: &mut W,
    kind: u8,
    request_id: u16,
    content: &[u8],
) -> std::io::Result<()> {
    let length = u16::try_from(content.len())
        .map_err(|_| std::io::Error::other("fastcgi record too large"))?;
    let mut header = [0u8; 8];
    header[0] = FCGI_VERSION;
    header[1] = kind;
    header[2] = (request_id >> 8) as u8;
    header[3] = (request_id & 0xff) as u8;
    header[4] = (length >> 8) as u8;
    header[5] = (length & 0xff) as u8;
    // padding length and reserved are zero.
    stream.write_all(&header).await?;
    stream.write_all(content).await
}

async fn read_record<R: AsyncReadExt + Unpin>(
    stream: &mut R,
) -> std::io::Result<Option<(u8, u16, Vec<u8>)>> {
    let mut header = [0u8; 8];
    match stream.read_exact(&mut header).await {
        Ok(_) => {}
        Err(error) if error.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(None),
        Err(error) => return Err(error),
    }

    let kind = header[1];
    let request_id = u16::from_be_bytes([header[2], header[3]]);
    let content_length = u16::from_be_bytes([header[4], header[5]]) as usize;
    let padding_length = header[6] as usize;

    let mut content = vec![0u8; content_length];
    if content_length > 0 {
        stream.read_exact(&mut content).await?;
    }
    if padding_length > 0 {
        let mut padding = vec![0u8; padding_length];
        stream.read_exact(&mut padding).await?;
    }

    Ok(Some((kind, request_id, content)))
}

fn encode_params(params: &[(String, String)]) -> Vec<u8> {
    let mut buffer = Vec::new();
    for (name, value) in params {
        encode_length(&mut buffer, name.len());
        encode_length(&mut buffer, value.len());
        buffer.extend_from_slice(name.as_bytes());
        buffer.extend_from_slice(value.as_bytes());
    }
    buffer
}

fn encode_length(buffer: &mut Vec<u8>, length: usize) {
    if length < 128 {
        buffer.push(length as u8);
    } else {
        buffer.push(((length >> 24) as u8) | 0x80);
        buffer.push((length >> 16) as u8);
        buffer.push((length >> 8) as u8);
        buffer.push(length as u8);
    }
}

struct FastCgiResponse {
    status: StatusCode,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

fn parse_cgi_response(stdout: Vec<u8>) -> std::io::Result<FastCgiResponse> {
    let (header_bytes, body) = split_headers(&stdout);

    if header_bytes.is_empty() {
        return Ok(FastCgiResponse {
            status: StatusCode::OK,
            headers: Vec::new(),
            body: stdout,
        });
    }

    let text = String::from_utf8_lossy(header_bytes);
    let mut status = StatusCode::OK;
    let mut headers = Vec::new();

    for line in text.split('\n') {
        let line = line.trim_end_matches('\r');
        if line.is_empty() {
            continue;
        }
        let Some((name, value)) = line.split_once(':') else {
            continue;
        };
        let name = name.trim();
        let value = value.trim();
        if name.eq_ignore_ascii_case("status") {
            let code = value.split_whitespace().next().unwrap_or("200");
            if let Ok(code) = code.parse::<u16>() {
                status = StatusCode::from_u16(code).unwrap_or(StatusCode::OK);
            }
        } else {
            headers.push((name.to_string(), value.to_string()));
        }
    }

    Ok(FastCgiResponse {
        status,
        headers,
        body: body.to_vec(),
    })
}

fn split_headers(stdout: &[u8]) -> (&[u8], &[u8]) {
    if let Some(index) = find_subsequence(stdout, b"\r\n\r\n") {
        return (&stdout[..index], &stdout[index + 4..]);
    }
    if let Some(index) = find_subsequence(stdout, b"\n\n") {
        return (&stdout[..index], &stdout[index + 2..]);
    }
    (&[], stdout)
}

fn find_subsequence(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack
        .windows(needle.len())
        .position(|window| window == needle)
}

fn build_response(response: FastCgiResponse) -> Response {
    let mut builder = Response::builder().status(response.status);

    for (name, value) in response.headers {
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
        if let Ok(header_value) = HeaderValue::from_str(&value) {
            builder = builder.header(header_name, header_value);
        }
    }

    builder
        .body(Body::from(response.body))
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
}

fn redirect(location: &str) -> Response {
    match HeaderValue::from_str(location) {
        Ok(value) => Response::builder()
            .status(StatusCode::MOVED_PERMANENTLY)
            .header(axum::http::header::LOCATION, value)
            .body(Body::empty())
            .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response()),
        Err(_) => text(StatusCode::BAD_REQUEST, "invalid redirect"),
    }
}

fn text(status: StatusCode, message: impl Into<String>) -> Response {
    (status, message.into()).into_response()
}

fn truncate(value: &str, limit: usize) -> String {
    value.chars().take(limit).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn docroot() -> tempfile::TempDir {
        let root = tempfile::tempdir().unwrap();
        std::fs::write(root.path().join("index.php"), "<?php").unwrap();
        std::fs::create_dir_all(root.path().join("wp-admin")).unwrap();
        std::fs::write(root.path().join("wp-admin/index.php"), "<?php").unwrap();
        std::fs::create_dir_all(root.path().join("wp-content/uploads")).unwrap();
        std::fs::write(root.path().join("wp-content/uploads/shell.php"), "<?php").unwrap();
        std::fs::write(root.path().join(".env"), "SECRET=1").unwrap();
        std::fs::create_dir_all(root.path().join(".git")).unwrap();
        std::fs::write(root.path().join(".git/config"), "").unwrap();
        std::fs::write(root.path().join("style.css"), "body{}").unwrap();
        root
    }

    #[test]
    fn dotfiles_are_forbidden() {
        let root = docroot();
        for path in [
            "/.env",
            "/.git/config",
            "/%2egit/config",
            "/wp-admin/.htaccess",
        ] {
            assert!(
                matches!(resolve(root.path(), path, ""), Resolved::Forbidden),
                "{path}"
            );
        }
    }

    #[test]
    fn php_in_uploads_is_not_executed() {
        let root = docroot();
        assert!(matches!(
            resolve(root.path(), "/wp-content/uploads/shell.php", ""),
            Resolved::Forbidden
        ));
    }

    #[test]
    fn directory_redirects_use_the_normalized_path() {
        let root = docroot();
        match resolve(root.path(), "//wp-admin", "a=1") {
            Resolved::Redirect(location) => assert_eq!(location, "/wp-admin/?a=1"),
            _ => panic!("expected a redirect"),
        }
    }

    #[test]
    fn symlinks_out_of_the_docroot_are_forbidden() {
        let root = docroot();
        let outside = tempfile::tempdir().unwrap();
        std::fs::write(outside.path().join("secret.txt"), "x").unwrap();
        std::os::unix::fs::symlink(outside.path(), root.path().join("escape")).unwrap();

        assert!(matches!(
            resolve(root.path(), "/escape/", ""),
            Resolved::Forbidden
        ));
        assert!(matches!(
            resolve(root.path(), "/escape/secret.txt", ""),
            Resolved::Forbidden
        ));
    }

    #[test]
    fn pretty_permalinks_and_static_files_resolve() {
        let root = docroot();
        assert!(matches!(
            resolve(root.path(), "/hello-world/", ""),
            Resolved::FrontController
        ));
        assert!(matches!(
            resolve(root.path(), "/style.css", ""),
            Resolved::Static(_)
        ));
        assert!(matches!(
            resolve(root.path(), "/", ""),
            Resolved::Php { .. }
        ));
    }

    #[test]
    fn proxy_and_underscore_headers_are_not_passed_to_php() {
        let root = docroot();
        let state = FastCgiState {
            socket: PathBuf::new(),
            docroot: root.path().to_path_buf(),
            trust_forwarded: false,
            next_id: Arc::new(AtomicU64::new(1)),
            health: Health {
                status: "ok",
                web_kind: "fastcgi",
                fpm_socket: String::new(),
                docroot: String::new(),
            },
        };
        let mut headers = BTreeMap::new();
        headers.insert("proxy".to_string(), vec!["http://evil:8080".to_string()]);
        headers.insert("x_forwarded_for".to_string(), vec!["1.2.3.4".to_string()]);
        headers.insert("x-custom".to_string(), vec!["kept".to_string()]);

        let params = build_params(
            &state,
            &root.path().join("index.php"),
            "/index.php",
            &Method::GET,
            "/",
            "",
            &headers,
            "198.51.100.7",
            "http",
            0,
        );
        let names: Vec<&str> = params.iter().map(|(name, _)| name.as_str()).collect();

        assert!(!names.contains(&"HTTP_PROXY"));
        assert!(!names.contains(&"HTTP_X_FORWARDED_FOR"));
        assert!(names.contains(&"HTTP_X_CUSTOM"));
    }
}
