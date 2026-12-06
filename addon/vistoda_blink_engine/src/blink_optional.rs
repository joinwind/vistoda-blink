//! Cloud answers that only say "this account or device has no such feature", and a small
//! memory of them, so the same question is not put to Blink again and again.

use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

use reqwest::StatusCode;

/// A Sync Module without local storage answers 400 or 404 here; that is not an error.
pub fn is_local_storage_status(path: &str) -> bool {
    path.ends_with("/local_storage/status")
}

pub fn is_programs(path: &str) -> bool {
    path.contains("/programs")
}

pub fn is_optional_sync_module(path: &str) -> bool {
    path.starts_with("/network/") && path.ends_with("/syncmodules")
}

/// Mini cameras have no signals (temperature, Wi-Fi): Blink answers 404.
pub fn is_camera_signals(path: &str) -> bool {
    path.starts_with("/network/") && path.ends_with("/signals")
}

/// Closing a live command that already ended is answered 404.
pub fn is_command_done(path: &str) -> bool {
    path.contains("/commands/") && path.ends_with("/done")
}

/// True when this status on this path is an ordinary answer, not a failure.
pub fn is_expected_absence(status: StatusCode, path: &str) -> bool {
    let absent = status == StatusCode::NOT_FOUND;
    (absent
        && (is_optional_sync_module(path)
            || is_programs(path)
            || is_camera_signals(path)
            || is_command_done(path)))
        || (is_local_storage_status(path) && (absent || status == StatusCode::BAD_REQUEST))
}

/// Things Blink said are not there, each remembered for `ttl` (or until restart).
pub struct AbsentMemory {
    ttl: Option<Duration>,
    seen: HashMap<String, Instant>,
}

impl AbsentMemory {
    /// A Sync Module without a USB drive: ask again after a quarter of an hour.
    pub fn usb() -> Self {
        Self::new(Some(Duration::from_secs(15 * 60)))
    }

    /// A camera without signals will not grow them: ask again only after a restart.
    pub fn signals() -> Self {
        Self::new(None)
    }

    fn new(ttl: Option<Duration>) -> Self {
        Self {
            ttl,
            seen: HashMap::new(),
        }
    }

    pub fn is_absent(&self, key: &str, now: Instant) -> bool {
        self.seen.get(key).is_some_and(|at| {
            self.ttl
                .is_none_or(|ttl| now.saturating_duration_since(*at) < ttl)
        })
    }

    pub fn note_absent(&mut self, key: &str, now: Instant) {
        self.seen.insert(key.to_owned(), now);
    }

    pub fn note_present(&mut self, key: &str) {
        self.seen.remove(key);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_missing_feature_is_an_ordinary_answer() {
        let missing = StatusCode::NOT_FOUND;
        assert!(is_expected_absence(missing, "/network/1/camera/2/signals"));
        assert!(is_expected_absence(
            missing,
            "/accounts/1/networks/2/commands/3/done"
        ));
        assert!(!is_expected_absence(missing, "/network/1/camera/2/config"));
        assert!(!is_expected_absence(
            StatusCode::TOO_MANY_REQUESTS,
            "/network/1/camera/2/signals"
        ));
        assert!(!is_expected_absence(
            StatusCode::BAD_REQUEST,
            "/network/1/camera/2/signals"
        ));
        assert!(is_expected_absence(
            StatusCode::BAD_REQUEST,
            "/api/v1/accounts/1/networks/2/sync_modules/3/local_storage/status"
        ));
    }

    #[test]
    fn a_usb_answer_is_remembered_for_a_quarter_of_an_hour_only() {
        let start = Instant::now();
        let mut memory = AbsentMemory::usb();
        assert!(!memory.is_absent("3", start));
        memory.note_absent("3", start);
        assert!(memory.is_absent("3", start + Duration::from_secs(14 * 60)));
        assert!(!memory.is_absent("3", start + Duration::from_secs(16 * 60)));
        assert!(!memory.is_absent("4", start));
        memory.note_absent("3", start);
        memory.note_present("3");
        assert!(!memory.is_absent("3", start));
    }

    #[test]
    fn a_camera_without_signals_is_remembered_until_restart() {
        let start = Instant::now();
        let mut memory = AbsentMemory::signals();
        memory.note_absent("7", start);
        assert!(memory.is_absent("7", start + Duration::from_secs(30 * 24 * 3600)));
    }
}
