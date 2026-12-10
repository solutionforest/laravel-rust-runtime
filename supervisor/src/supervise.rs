use std::collections::HashMap;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use anyhow::{bail, Context, Result};
use tokio::process::Command;
use tokio::time::{sleep, Instant};

use crate::config::Config;
use crate::release::ReleaseInfo;

pub fn log(message: impl AsRef<str>) {
    eprintln!("[supervisor] {}", message.as_ref());
}

/// Tracks live child PIDs so the supervisor can signal them on shutdown, even
/// though each child is awaited in its own task.
#[derive(Default)]
pub struct Registry {
    pids: Mutex<HashMap<String, i32>>,
}

impl Registry {
    pub fn new() -> Self {
        Self::default()
    }

    fn set(&self, name: &str, pid: i32) {
        self.pids.lock().unwrap().insert(name.to_string(), pid);
    }

    fn remove(&self, name: &str) {
        self.pids.lock().unwrap().remove(name);
    }

    pub fn signal_all(&self, signal: i32) {
        let pids = self.pids.lock().unwrap();
        for (name, pid) in pids.iter() {
            if *pid > 0 {
                // SAFETY: sending a signal to a PID we spawned and have not reaped.
                unsafe {
                    libc::kill(*pid, signal);
                }
                log(format!("sent signal {signal} to {name} pid {pid}"));
            }
        }
    }
}

fn child_env(command: &mut Command, cfg: &Config) {
    if let Some(path) = &cfg.app_env_file {
        command.env("APP_ENV_FILE", path);
    } else {
        command.env_remove("APP_ENV_FILE");
    }
    command
        .env("APP_STORAGE_PATH", cfg.storage_dir())
        .env("QUEUE_CONNECTION", &cfg.queue_connection)
        .stdin(Stdio::null())
        .stdout(Stdio::inherit())
        .stderr(Stdio::inherit());
}

pub fn queue_command(cfg: &Config, release: &ReleaseInfo, queues: &str) -> Command {
    let mut command = Command::new(&cfg.php_bin);
    command
        .current_dir(&release.root)
        .arg(release.root.join("artisan"))
        .arg("queue:work")
        .arg(&cfg.queue_connection)
        .arg(format!("--queue={queues}"))
        .arg(format!("--tries={}", cfg.queue_tries))
        .arg(format!("--timeout={}", cfg.queue_timeout))
        .arg(format!("--sleep={}", cfg.queue_sleep))
        .arg("--no-interaction");
    child_env(&mut command, cfg);
    command
}

pub fn web_command(cfg: &Config, release: &ReleaseInfo) -> Command {
    let mut command = Command::new(&cfg.php_bin);
    command
        .current_dir(&release.root)
        .arg(&release.bridge)
        .arg(format!("--socket={}", cfg.socket_path().display()));
    child_env(&mut command, cfg);
    command
        .env("WEB_MAX_REQUESTS", cfg.web_max_requests.to_string())
        .env("WEB_MODE", &cfg.web_mode)
        .env("WEB_MODE_FILE", cfg.web_mode_file());
    command
}

fn schedule_command(cfg: &Config, release: &ReleaseInfo) -> Command {
    let mut command = Command::new(&cfg.php_bin);
    command
        .current_dir(&release.root)
        .arg(release.root.join("artisan"))
        .arg("schedule:run")
        .arg("--no-interaction");
    child_env(&mut command, cfg);
    command
}

/// Run a long-lived child, restarting it with bounded backoff whenever it exits
/// while the supervisor is still draining/serving.
pub async fn run_service(
    name: String,
    cfg: Arc<Config>,
    release: Arc<ReleaseInfo>,
    registry: Arc<Registry>,
    shutdown: Arc<AtomicBool>,
    build: impl Fn(&Config, &ReleaseInfo) -> Command,
) {
    let mut backoff = Duration::from_millis(500);

    while !shutdown.load(Ordering::SeqCst) {
        let mut command = build(&cfg, &release);

        match command.spawn() {
            Ok(mut child) => {
                let pid = child.id().unwrap_or(0) as i32;
                registry.set(&name, pid);
                log(format!("{name}: started pid {pid}"));
                backoff = Duration::from_millis(500);

                let status = child.wait().await;

                registry.remove(&name);

                if shutdown.load(Ordering::SeqCst) {
                    log(format!("{name}: stopped during shutdown"));
                    break;
                }

                match status {
                    Ok(status) => log(format!("{name}: exited with {status}, restarting")),
                    Err(error) => log(format!("{name}: wait error {error}, restarting")),
                }
            }
            Err(error) => {
                log(format!("{name}: failed to spawn: {error}"));
            }
        }

        if shutdown.load(Ordering::SeqCst) {
            break;
        }

        sleep(backoff).await;
        backoff = std::cmp::min(backoff * 2, Duration::from_secs(5));
    }
}

/// Run `artisan migrate --force` before workers start, retrying while the
/// database container is still coming up.
pub async fn run_migrations(cfg: &Config, release: &ReleaseInfo) -> Result<()> {
    let deadline = Instant::now() + Duration::from_secs(120);

    loop {
        let mut command = Command::new(&cfg.php_bin);
        command
            .current_dir(&release.root)
            .arg(release.root.join("artisan"))
            .arg("migrate")
            .arg("--force")
            .arg("--no-interaction");
        child_env(&mut command, cfg);

        let status = command.status().await.context("running migrations")?;

        if status.success() {
            let marker = cfg.state_dir.join(".migrated");
            let _ = std::fs::write(&marker, b"ok\n");
            log(format!("migrations completed (marker {})", marker.display()));
            return Ok(());
        }

        if Instant::now() >= deadline {
            bail!("migrations failed repeatedly; database did not become ready");
        }

        log("migrations failed, retrying in 2s");
        sleep(Duration::from_secs(2)).await;
    }
}

/// One schedule tick. Kept short-lived so Laravel owns all schedule semantics
/// (mutexes, withoutOverlapping, queued jobs) exactly like a cron invocation.
pub async fn run_schedule_tick(cfg: &Config, release: &ReleaseInfo, registry: Arc<Registry>, shutdown: Arc<AtomicBool>) {
    if shutdown.load(Ordering::SeqCst) {
        return;
    }

    let mut command = schedule_command(cfg, release);

    match command.spawn() {
        Ok(mut child) => {
            let pid = child.id().unwrap_or(0) as i32;
            registry.set("schedule", pid);
            log(format!("schedule: started tick pid {pid}"));

            match child.wait().await {
                Ok(status) if status.success() => log("schedule: tick completed"),
                Ok(status) => log(format!("schedule: tick exited with {status}")),
                Err(error) => log(format!("schedule: tick wait error {error}")),
            }

            registry.remove("schedule");
        }
        Err(error) => log(format!("schedule: failed to spawn tick: {error}")),
    }
}

/// Supervise a foreground PHP-FPM master. The Unix socket is removed before
/// every spawn so a restarted master can bind it again.
pub async fn run_php_fpm(cfg: Arc<Config>, registry: Arc<Registry>, shutdown: Arc<AtomicBool>) {
    let socket = cfg.fastcgi_socket();
    let mut backoff = Duration::from_millis(500);

    while !shutdown.load(Ordering::SeqCst) {
        let _ = std::fs::remove_file(&socket);

        let mut command = Command::new(&cfg.php_fpm_bin);
        command
            .arg("-F")
            .current_dir(&cfg.fastcgi_docroot)
            .stdin(Stdio::null())
            .stdout(Stdio::inherit())
            .stderr(Stdio::inherit());

        match command.spawn() {
            Ok(mut child) => {
                let pid = child.id().unwrap_or(0) as i32;
                registry.set("php-fpm", pid);
                log(format!("php-fpm: started pid {pid} (socket {})", socket.display()));
                backoff = Duration::from_millis(500);

                let status = child.wait().await;
                registry.remove("php-fpm");

                if shutdown.load(Ordering::SeqCst) {
                    log("php-fpm: stopped during shutdown");
                    break;
                }

                match status {
                    Ok(status) => log(format!("php-fpm: exited with {status}, restarting")),
                    Err(error) => log(format!("php-fpm: wait error {error}, restarting")),
                }
            }
            Err(error) => log(format!("php-fpm: failed to spawn: {error}")),
        }

        if shutdown.load(Ordering::SeqCst) {
            break;
        }
        sleep(backoff).await;
        backoff = std::cmp::min(backoff * 2, Duration::from_secs(5));
    }
}
