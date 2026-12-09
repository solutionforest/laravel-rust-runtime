use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use tokio::time::sleep;

use crate::config::Config;
use crate::release::ReleaseInfo;
use crate::supervise::{log, run_schedule_tick, Registry};

fn seconds_until_next_minute() -> Duration {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    let seconds_into_minute = now.as_secs() % 60;
    let nanos = now.subsec_nanos() as u64;

    let mut wait = Duration::from_secs(60 - seconds_into_minute);
    // Remove the sub-second part already elapsed, then add a small margin so we
    // land just after the wall-clock minute boundary.
    wait = wait.saturating_sub(Duration::from_nanos(nanos)) + Duration::from_millis(50);
    wait
}

async fn sleep_cancellable(duration: Duration, shutdown: &AtomicBool) {
    let mut remaining = duration;

    while !shutdown.load(Ordering::SeqCst) && !remaining.is_zero() {
        let step = remaining.min(Duration::from_millis(200));
        sleep(step).await;
        remaining = remaining.saturating_sub(step);
    }
}

/// Replaces Linux cron: fires a native `php artisan schedule:run` once at boot
/// and then on every wall-clock minute, in its own short-lived child process.
pub async fn run_scheduler(
    cfg: Arc<Config>,
    release: Arc<ReleaseInfo>,
    registry: Arc<Registry>,
    shutdown: Arc<AtomicBool>,
) {
    log(format!(
        "schedule: enabled, native schedule:run every 60s (timezone from app env)"
    ));

    // Run one tick immediately so a freshly started stack reports a heartbeat
    // without waiting for the next minute boundary.
    run_schedule_tick(&cfg, &release, registry.clone(), shutdown.clone()).await;

    loop {
        sleep_cancellable(seconds_until_next_minute(), &shutdown).await;

        if shutdown.load(Ordering::SeqCst) {
            break;
        }

        run_schedule_tick(&cfg, &release, registry.clone(), shutdown.clone()).await;
    }
}
