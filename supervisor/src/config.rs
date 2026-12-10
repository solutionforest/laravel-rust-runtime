use std::env;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result};

#[derive(Debug, Clone)]
pub struct Config {
    pub app_zip: PathBuf,
    pub php_bin: PathBuf,
    pub state_dir: PathBuf,
    pub app_env_file: Option<PathBuf>,
    pub http_listen: String,
    pub queue_connection: String,
    pub queue_name: String,
    pub queue_tries: u32,
    pub queue_timeout: u32,
    pub queue_workers: usize,
    pub queue_sleep: u32,
    pub web_workers: usize,
    pub schedule_enabled: bool,
    pub run_migrations: bool,
    pub expected_php: String,
}

fn env_or(key: &str, default: &str) -> String {
    env::var(key)
        .ok()
        .filter(|value| !value.trim().is_empty())
        .unwrap_or_else(|| default.to_string())
}

fn env_bool(key: &str, default: bool) -> bool {
    match env::var(key) {
        Ok(value) => matches!(
            value.trim().to_ascii_lowercase().as_str(),
            "1" | "true" | "yes" | "on"
        ),
        Err(_) => default,
    }
}

impl Config {
    pub fn from_env(embedded_dir: Option<&Path>) -> Result<Self> {
        let queue_tries = env_or("QUEUE_TRIES", "3")
            .parse::<u32>()
            .context("QUEUE_TRIES must be an integer")?;
        let queue_timeout = env_or("QUEUE_TIMEOUT", "60")
            .parse::<u32>()
            .context("QUEUE_TIMEOUT must be an integer")?;
        let queue_sleep = env_or("QUEUE_SLEEP", "1")
            .parse::<u32>()
            .context("QUEUE_SLEEP must be an integer")?;
        let queue_workers = env_or("QUEUE_WORKERS", "1")
            .parse::<usize>()
            .context("QUEUE_WORKERS must be an integer")?;
        let web_workers = env_or("WEB_WORKERS", "1")
            .parse::<usize>()
            .context("WEB_WORKERS must be an integer")?
            .max(1);

        let (app_zip, php_bin, state_default) = match embedded_dir {
            Some(directory) => (
                directory.join("app.zip"),
                directory.join("php"),
                directory.to_path_buf(),
            ),
            None => (
                PathBuf::from(env_or("APP_ZIP", "/app/dist/app.zip")),
                PathBuf::from(env_or("PHP_BIN", "/opt/php/bin/php")),
                PathBuf::from("/data"),
            ),
        };
        let state_dir = env::var_os("STATE_DIR")
            .filter(|value| !value.is_empty())
            .map(PathBuf::from)
            .unwrap_or(state_default);
        let app_env_file = env::var_os("APP_ENV_FILE")
            .filter(|value| !value.is_empty())
            .map(PathBuf::from)
            .or_else(|| {
                embedded_dir
                    .is_none()
                    .then(|| PathBuf::from("/config/app.env"))
            });
        let default_listen = match env::var("PORT") {
            Ok(port) => format!("[::]:{port}"),
            Err(_) => "0.0.0.0:8080".to_string(),
        };

        Ok(Self {
            app_zip,
            php_bin,
            state_dir,
            app_env_file,
            http_listen: env_or("HTTP_LISTEN", &default_listen),
            queue_connection: env_or(
                "QUEUE_CONNECTION",
                if embedded_dir.is_some() {
                    "database"
                } else {
                    "redis"
                },
            ),
            queue_name: env_or("QUEUE_NAME", "default"),
            queue_tries,
            queue_timeout,
            queue_workers,
            queue_sleep,
            web_workers,
            schedule_enabled: env_bool("SCHEDULE_ENABLED", true),
            run_migrations: env_bool("RUN_MIGRATIONS", true),
            expected_php: env_or("EXPECTED_PHP_VERSION", "8.3.32"),
        })
    }

    pub fn releases_dir(&self) -> PathBuf {
        self.state_dir.join("releases")
    }

    pub fn runtime_dir(&self) -> PathBuf {
        self.state_dir.join("runtime")
    }

    pub fn storage_dir(&self) -> PathBuf {
        self.state_dir.join("storage")
    }

    pub fn socket_path(&self) -> PathBuf {
        self.runtime_dir().join("web.sock")
    }
}
