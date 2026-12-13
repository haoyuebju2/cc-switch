//! Background scheduler for automatic usage sync.

use std::sync::{Arc, OnceLock};
use std::time::Duration;

use tauri::{AppHandle, Emitter};
use tokio::sync::Notify;

use crate::database::Database;

pub const EVENT_USAGE_SYNC_STATUS: &str = "usage-sync-status-updated";

/// First automatic run waits for startup work (session scan, rollup) to settle.
const STARTUP_DELAY: Duration = Duration::from_secs(20);

static APP_HANDLE: OnceLock<AppHandle> = OnceLock::new();

fn wake() -> &'static Arc<Notify> {
    static WAKE: OnceLock<Arc<Notify>> = OnceLock::new();
    WAKE.get_or_init(|| Arc::new(Notify::new()))
}

/// Re-evaluate the schedule now (preferences changed).
pub(crate) fn notify_settings_changed() {
    wake().notify_one();
}

pub(crate) fn emit_status_changed() {
    if let Some(app) = APP_HANDLE.get() {
        if let Err(error) = app.emit(EVENT_USAGE_SYNC_STATUS, ()) {
            log::debug!("[UsageSync] failed to emit status event: {error}");
        }
    }
}

use super::{Phases, Trigger};
use crate::settings::UsageSyncSettings;
use tokio::time::Instant;

#[derive(Default)]
struct Schedule {
    upload: Option<Instant>,
    download: Option<Instant>,
}

impl Schedule {
    fn tick(&mut self, s: &UsageSyncSettings, now: Instant) -> (Phases, Option<Instant>) {
        let allowed = Trigger::Scheduled(Phases {
            upload: true,
            download: true,
        })
        .phases(s);
        let due = Phases {
            upload: allowed.upload && self.upload.is_none_or(|t| now >= t),
            download: allowed.download && self.download.is_none_or(|t| now >= t),
        };
        let deadline = |minutes: u32| now + Duration::from_secs(60 * u64::from(minutes));
        if due.upload {
            self.upload = Some(deadline(s.normalized_interval_minutes()));
        }
        if due.download {
            self.download = Some(deadline(s.download_minutes()));
        }
        let next = [
            self.upload.filter(|_| allowed.upload),
            self.download.filter(|_| allowed.download),
        ]
        .into_iter()
        .flatten()
        .min();
        (due, next)
    }
}

pub fn start_worker(db: Arc<Database>, app: AppHandle) {
    let _ = APP_HANDLE.set(app);
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(STARTUP_DELAY).await;
        let mut schedule = Schedule::default();
        loop {
            let settings = crate::settings::get_usage_sync_settings();
            let (due, next) = schedule.tick(&settings, Instant::now());
            if due.upload || due.download {
                if let Err(error) = super::run_sync(&db, Trigger::Scheduled(due)).await {
                    log::warn!("[UsageSync] automatic sync failed: {error}");
                }
            }
            tokio::select! {
                _ = tokio::time::sleep_until(next.unwrap_or_else(|| Instant::now() + Duration::from_secs(86400))) => {}
                _ = wake().notified() => schedule = Schedule::default(),
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::settings::UsageSyncDirection;
    #[test]
    fn independent_deadlines_legacy_and_page_mode() {
        let mut s: UsageSyncSettings =
            serde_json::from_str(r#"{"enabled":true,"intervalMinutes":15}"#).unwrap();
        assert_eq!(s.download_minutes(), 15);
        s.download_interval_minutes = Some(60);
        let now = Instant::now();
        let mut schedule = Schedule::default();
        for min in [0, 15, 30, 45, 60] {
            let (p, _) = schedule.tick(&s, now + Duration::from_secs(min * 60));
            assert!(p.upload);
            assert_eq!(p.download, min % 60 == 0);
        }
        s.download_interval_minutes = Some(0);
        assert!(!Schedule::default().tick(&s, now).0.download);
        assert_eq!(
            Trigger::Page.phases(&s),
            Phases {
                upload: false,
                download: true
            }
        );
        s.direction = UsageSyncDirection::Upload;
        assert!(!Trigger::Page.phases(&s).download);
        s.direction = UsageSyncDirection::Download;
        assert!(Schedule::default().tick(&s, now).1.is_none());
        s.auto_sync = false;
        assert!(!Trigger::Page.phases(&s).download);
        assert_eq!(
            Trigger::Manual.phases(&s),
            Phases {
                upload: false,
                download: true
            }
        );
        s.enabled = false;
        assert!(!Trigger::Manual.phases(&s).download);
    }
}
