use std::collections::HashSet;
use std::env;
use std::path::{Path, PathBuf};

use anyhow::{ensure, Context, Result};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QueuePool {
    pub name: String,
    pub workers: usize,
}

#[derive(Debug, Clone)]
pub struct Config {
    pub app_zip: PathBuf,
    pub php_bin: PathBuf,
    pub state_dir: PathBuf,
    pub app_env_file: Option<PathBuf>,
    pub http_listen: String,
    pub queue_connection: String,
    pub queue_pools: Vec<QueuePool>,
    pub queue_tries: u32,
    pub queue_timeout: u32,
    pub queue_sleep: u32,
    pub web_kind: String,
    pub web_mode: String,
    pub web_workers: usize,
    pub web_max_requests: usize,
    pub schedule_enabled: bool,
    pub run_migrations: bool,
    pub expected_php: String,
    pub fastcgi_docroot: PathBuf,
    pub php_fpm_bin: PathBuf,
    pub manage_php_fpm: bool,
    pub trust_forwarded_headers: bool,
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

fn queue_pools(spec: &str, legacy_name: String, legacy_workers: &str) -> Result<Vec<QueuePool>> {
    if spec.trim().is_empty() {
        return Ok(vec![QueuePool {
            name: legacy_name,
            workers: legacy_workers
                .parse()
                .context("QUEUE_WORKERS must be a non-negative integer")?,
        }]);
    }

    let mut names = HashSet::new();
    spec.split(',')
        .map(|entry| {
            let (name, workers) = entry
                .split_once('=')
                .context("QUEUE_POOLS entries must use queue=workers")?;
            let name = name.trim();
            ensure!(
                !name.is_empty() && !name.chars().any(char::is_control),
                "QUEUE_POOLS requires a valid queue name"
            );
            ensure!(names.insert(name), "duplicate queue in QUEUE_POOLS: {name}");

            Ok(QueuePool {
                name: name.to_owned(),
                workers: workers.trim().parse().with_context(|| {
                    format!("QUEUE_POOLS count for {name} must be a non-negative integer")
                })?,
            })
        })
        .collect()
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
        let queue_pools = queue_pools(
            &env_or("QUEUE_POOLS", ""),
            env_or("QUEUE_NAME", "default"),
            &env_or("QUEUE_WORKERS", "1"),
        )?;
        let web_kind = match env_or("WEB_KIND", "laravel").to_ascii_lowercase().as_str() {
            "fastcgi" => "fastcgi".to_string(),
            _ => "laravel".to_string(),
        };
        let web_mode = match env_or("WEB_MODE", "auto").to_ascii_lowercase().as_str() {
            "basic" => "basic".to_string(),
            "octane" => "octane".to_string(),
            _ => "auto".to_string(),
        };
        let web_workers = env_or("WEB_WORKERS", "1")
            .parse::<usize>()
            .context("WEB_WORKERS must be a non-negative integer")?;
        let web_max_requests = env_or("WEB_MAX_REQUESTS", "500")
            .parse::<usize>()
            .context("WEB_MAX_REQUESTS must be a non-negative integer")?;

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
            queue_pools,
            queue_tries,
            queue_timeout,
            queue_sleep,
            web_kind,
            web_mode,
            web_workers,
            web_max_requests,
            schedule_enabled: env_bool("SCHEDULE_ENABLED", true),
            run_migrations: env_bool("RUN_MIGRATIONS", false),
            expected_php: env_or("EXPECTED_PHP_VERSION", "8.3.32"),
            fastcgi_docroot: PathBuf::from(env_or("FASTCGI_DOCROOT", "/var/www/html")),
            php_fpm_bin: PathBuf::from(env_or("PHP_FPM_BIN", "/usr/local/sbin/php-fpm")),
            manage_php_fpm: env_bool("MANAGE_PHP_FPM", true),
            trust_forwarded_headers: env_bool("TRUST_FORWARDED_HEADERS", false),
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

    pub fn web_mode_file(&self) -> PathBuf {
        self.runtime_dir().join("web-mode")
    }

    pub fn fastcgi_socket(&self) -> PathBuf {
        self.runtime_dir().join("php-fpm.sock")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dedicated_pools_override_legacy_options_and_keep_zero_counts() {
        let pools =
            queue_pools("image=4, default = 4, high=2, low=0", "old".into(), "bad").unwrap();
        let allocations: Vec<_> = pools
            .iter()
            .map(|pool| (pool.name.as_str(), pool.workers))
            .collect();
        assert_eq!(
            allocations,
            [("image", 4), ("default", 4), ("high", 2), ("low", 0)]
        );
    }

    #[test]
    fn legacy_pool_keeps_the_ordered_queue_list_and_worker_count() {
        let pools = queue_pools("", "high,default".into(), "2").unwrap();
        assert_eq!(
            pools,
            [QueuePool {
                name: "high,default".into(),
                workers: 2
            }]
        );
    }

    #[test]
    fn rejects_invalid_pools_instead_of_starting_partial_configuration() {
        for invalid in [
            "image=4,image=2",
            "image=-1",
            "=4",
            "image=",
            "image:4",
            "image=4,",
        ] {
            assert!(
                queue_pools(invalid, "default".into(), "1").is_err(),
                "{invalid}"
            );
        }
    }
}
