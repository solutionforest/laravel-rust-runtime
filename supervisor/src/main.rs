mod config;
mod fastcgi;
mod forwarded;
mod ipc;
mod release;
mod scheduler;
mod supervise;
mod web;

use std::fs;
use std::net::SocketAddr;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

use anyhow::{bail, Context, Result};
use tokio::net::UnixListener;
use tokio::time::sleep;

use config::Config;
use release::ReleaseInfo;
use supervise::{log, Registry};

fn prepare_dirs(cfg: &Config) -> Result<()> {
    let storage = cfg.storage_dir();

    for directory in [
        cfg.state_dir.clone(),
        cfg.releases_dir(),
        cfg.runtime_dir(),
        storage.join("app").join("public"),
        storage.join("framework").join("cache").join("data"),
        storage.join("framework").join("sessions"),
        storage.join("framework").join("views"),
        storage.join("logs"),
    ] {
        fs::create_dir_all(&directory)
            .with_context(|| format!("creating {}", directory.display()))?;
    }

    Ok(())
}

async fn accept_loop(
    listener: UnixListener,
    pool: Arc<web::WorkerPool>,
    shutdown: Arc<AtomicBool>,
) {
    loop {
        tokio::select! {
            accepted = listener.accept() => {
                match accepted {
                    Ok((stream, _)) => {
                        let connected = pool.add(stream).await;
                        log(format!("web: PHP web worker connected ({connected} connected)"));
                    }
                    Err(error) => {
                        log(format!("web: accept error: {error}"));
                        sleep(Duration::from_millis(200)).await;
                    }
                }
            }
            _ = sleep(Duration::from_millis(500)) => {
                if shutdown.load(Ordering::SeqCst) {
                    break;
                }
            }
        }
    }
}

async fn wait_for_signal() {
    use tokio::signal::unix::{signal, SignalKind};

    let mut terminate = signal(SignalKind::terminate()).expect("install SIGTERM handler");
    let mut interrupt = signal(SignalKind::interrupt()).expect("install SIGINT handler");

    tokio::select! {
        _ = terminate.recv() => {}
        _ = interrupt.recv() => {}
    }
}

async fn run_fastcgi(cfg: Arc<Config>) -> Result<()> {
    log(format!(
        "fastcgi mode: docroot={} php-fpm={} socket={}",
        cfg.fastcgi_docroot.display(),
        cfg.php_fpm_bin.display(),
        cfg.fastcgi_socket().display()
    ));

    if !cfg.fastcgi_docroot.is_dir() {
        bail!(
            "FASTCGI_DOCROOT is not a directory: {}",
            cfg.fastcgi_docroot.display()
        );
    }
    if cfg.php_fpm_bin.is_absolute() && !cfg.php_fpm_bin.is_file() {
        bail!("PHP-FPM binary not found at {}", cfg.php_fpm_bin.display());
    }

    prepare_dirs(&cfg)?;

    let socket = cfg.fastcgi_socket();
    if cfg.manage_php_fpm {
        let _ = fs::remove_file(&socket);
    }

    let shutdown = Arc::new(AtomicBool::new(false));
    let registry = Arc::new(Registry::new());

    if cfg.manage_php_fpm {
        tokio::spawn(supervise::run_php_fpm(
            cfg.clone(),
            registry.clone(),
            shutdown.clone(),
        ));
    } else {
        log("php-fpm: MANAGE_PHP_FPM=false, expecting an external PHP-FPM");
    }

    let deadline = tokio::time::Instant::now() + Duration::from_secs(60);
    loop {
        if tokio::net::UnixStream::connect(&socket).await.is_ok() {
            log("php-fpm: unix socket is ready");
            break;
        }
        if tokio::time::Instant::now() >= deadline {
            log("php-fpm: socket not ready after 60s; serving 502 until it appears");
            break;
        }
        sleep(Duration::from_millis(200)).await;
    }

    let health = fastcgi::Health {
        status: "ok",
        web_kind: "fastcgi",
        fpm_socket: socket.display().to_string(),
        docroot: cfg.fastcgi_docroot.display().to_string(),
    };
    let state = fastcgi::FastCgiState {
        socket: socket.clone(),
        docroot: cfg.fastcgi_docroot.clone(),
        trust_forwarded: cfg.trust_forwarded_headers,
        next_id: Arc::new(AtomicU64::new(1)),
        health,
    };

    let addr: SocketAddr = cfg
        .http_listen
        .parse()
        .with_context(|| format!("invalid HTTP_LISTEN {}", cfg.http_listen))?;
    let tcp_listener = tokio::net::TcpListener::bind(addr).await?;
    log(format!(
        "http: listening on http://{addr} (fastcgi -> {})",
        socket.display()
    ));

    let app = fastcgi::router(state);
    let server = tokio::spawn(async move {
        axum::serve(
            tcp_listener,
            app.into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
    });

    wait_for_signal().await;
    log("received shutdown signal, draining children");

    shutdown.store(true, Ordering::SeqCst);
    registry.signal_all(libc::SIGTERM);
    sleep(Duration::from_secs(3)).await;
    registry.signal_all(libc::SIGKILL);

    server.abort();
    if cfg.manage_php_fpm {
        let _ = fs::remove_file(&socket);
    }
    log("supervisor stopped");

    Ok(())
}

async fn start_web(
    cfg: Arc<Config>,
    release: Arc<ReleaseInfo>,
    registry: Arc<Registry>,
    shutdown: Arc<AtomicBool>,
) -> Result<tokio::task::JoinHandle<std::io::Result<()>>> {
    let addr: SocketAddr = cfg
        .http_listen
        .parse()
        .with_context(|| format!("invalid HTTP_LISTEN {}", cfg.http_listen))?;
    let tcp_listener = tokio::net::TcpListener::bind(addr)
        .await
        .with_context(|| format!("binding HTTP listener {addr}"))?;

    // A new PHP worker records the resolved mode after boot.
    let _ = fs::remove_file(cfg.web_mode_file());
    let socket_path = cfg.socket_path();
    if socket_path.exists() {
        fs::remove_file(&socket_path)
            .with_context(|| format!("removing stale unix socket {}", socket_path.display()))?;
    }
    let listener = UnixListener::bind(&socket_path)
        .with_context(|| format!("binding unix socket {}", socket_path.display()))?;
    log(format!("web: ipc socket {}", socket_path.display()));
    let pool = Arc::new(web::WorkerPool::new());

    tokio::spawn(accept_loop(listener, pool.clone(), shutdown.clone()));
    for index in 0..cfg.web_workers {
        tokio::spawn(supervise::run_service(
            format!("web-{}", index + 1),
            cfg.clone(),
            release.clone(),
            registry.clone(),
            shutdown.clone(),
            supervise::web_command,
        ));
    }

    let health = web::Health {
        status: "ok",
        release: release.digest.clone(),
        release_reused: release.reused,
        target_arch: std::env::consts::ARCH.to_string(),
        php: cfg.expected_php.clone(),
        queue_connection: cfg.queue_connection.clone(),
        queue_name: cfg
            .queue_pools
            .iter()
            .map(|group| group.name.as_str())
            .collect::<Vec<_>>()
            .join(","),
        schedule_enabled: cfg.schedule_enabled,
        web_max_requests: cfg.web_max_requests,
        web_mode: cfg.web_mode.clone(),
    };
    let app = web::router(web::WebState {
        pool,
        public_dir: release.public_dir.clone(),
        mode_file: cfg.web_mode_file(),
        trust_forwarded: cfg.trust_forwarded_headers,
        next_id: Arc::new(AtomicU64::new(1)),
        health,
    });
    log(format!("http: listening on http://{addr}"));
    Ok(tokio::spawn(async move {
        axum::serve(
            tcp_listener,
            app.into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
    }))
}

#[tokio::main]
async fn main() -> Result<()> {
    #[cfg(feature = "embedded")]
    let embedded = tempfile::Builder::new()
        .prefix("laravel-")
        .tempdir()
        .context("creating private directory for the embedded PHP runtime")?;
    #[cfg(feature = "embedded")]
    let embedded_dir = Some(embedded.path());
    #[cfg(not(feature = "embedded"))]
    let embedded_dir = None;

    let cfg = Arc::new(Config::from_env(embedded_dir)?);
    #[cfg(feature = "embedded")]
    {
        use std::io::Write;
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};

        let php = include_bytes!(concat!(env!("CARGO_MANIFEST_DIR"), "/../dist/cloud/php"));
        let bundle = include_bytes!(concat!(env!("CARGO_MANIFEST_DIR"), "/../dist/app.zip"));
        let mut executable = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o700)
            .open(&cfg.php_bin)
            .context("creating embedded PHP executable")?;
        executable
            .write_all(php)
            .context("writing embedded PHP executable")?;
        executable.set_permissions(fs::Permissions::from_mode(0o500))?;
        fs::write(&cfg.app_zip, bundle).context("writing embedded Laravel bundle")?;
    }

    log(format!(
        "starting: php={} zip={} state={} env_file={}",
        cfg.php_bin.display(),
        cfg.app_zip.display(),
        cfg.state_dir.display(),
        cfg.app_env_file.as_deref().map_or_else(
            || "process environment".to_string(),
            |path| path.display().to_string(),
        )
    ));

    if cfg.web_kind == "fastcgi" {
        return run_fastcgi(cfg).await;
    }
    log(format!(
        "target: arch={} expected_php={} queue_connection={} web_mode={} web_workers={} web_max_requests={} schedule={}",
        std::env::consts::ARCH,
        cfg.expected_php,
        cfg.queue_connection,
        cfg.web_mode,
        cfg.web_workers,
        cfg.web_max_requests,
        cfg.schedule_enabled
    ));

    if cfg.php_bin.is_absolute() && !cfg.php_bin.is_file() {
        bail!("PHP binary not found at {}", cfg.php_bin.display());
    }

    if let Some(path) = &cfg.app_env_file {
        if !path.is_file() {
            bail!("external env file not found at {}", path.display());
        }
    }

    prepare_dirs(&cfg)?;

    let release: Arc<ReleaseInfo> =
        Arc::new(release::ensure_release(&cfg.releases_dir(), &cfg.app_zip)?);
    log(format!(
        "release ready: digest={} reused={} root={}",
        &release.digest[..release.digest.len().min(12)],
        release.reused,
        release.root.display()
    ));

    if cfg.web_workers > 0 && !release.bridge.is_file() {
        bail!("bundle is missing required file: bridge/web-worker.php");
    }

    if cfg.run_migrations {
        supervise::run_migrations(&cfg, &release).await?;
    }

    let shutdown = Arc::new(AtomicBool::new(false));
    let registry = Arc::new(Registry::new());
    let server = if cfg.web_workers > 0 {
        Some(
            start_web(
                cfg.clone(),
                release.clone(),
                registry.clone(),
                shutdown.clone(),
            )
            .await?,
        )
    } else {
        log("web: disabled");
        None
    };

    for (group_index, group) in cfg.queue_pools.iter().enumerate() {
        log(format!(
            "queue pool: {} workers={}",
            group.name, group.workers
        ));
        for worker_index in 0..group.workers {
            let queues = group.name.clone();
            tokio::spawn(supervise::run_service(
                format!("queue-{}-{}", group_index + 1, worker_index + 1),
                cfg.clone(),
                release.clone(),
                registry.clone(),
                shutdown.clone(),
                move |cfg, release| supervise::queue_command(cfg, release, &queues),
            ));
        }
    }

    if cfg.schedule_enabled {
        tokio::spawn(scheduler::run_scheduler(
            cfg.clone(),
            release.clone(),
            registry.clone(),
            shutdown.clone(),
        ));
    }

    wait_for_signal().await;
    log("received shutdown signal, draining children");

    shutdown.store(true, Ordering::SeqCst);
    registry.signal_all(libc::SIGTERM);
    sleep(Duration::from_secs(3)).await;
    registry.signal_all(libc::SIGKILL);

    if let Some(server) = server {
        server.abort();
        let _ = fs::remove_file(cfg.socket_path());
    }
    log("supervisor stopped");

    Ok(())
}
