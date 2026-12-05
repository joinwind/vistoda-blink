//! Pause between two motion recordings of the same camera, to spare batteries.
//! Kept in memory: after a restart the next event records at once.

use std::{
    collections::HashMap,
    sync::Mutex,
    time::{Duration, Instant},
};

#[derive(Default)]
pub struct Cooldown {
    /// When each camera's latest motion recording ends.
    ends: Mutex<HashMap<String, Instant>>,
}

impl Cooldown {
    /// True while `camera` must not start another motion recording.
    pub fn resting(&self, camera: &str, pause: Duration, now: Instant) -> bool {
        !pause.is_zero()
            && self
                .ends
                .lock()
                .is_ok_and(|ends| ends.get(camera).is_some_and(|end| now < *end + pause))
    }

    /// The recording never completed: do not rest for it.
    pub fn failed(&self, camera: &str) {
        if let Ok(mut ends) = self.ends.lock() {
            ends.remove(camera);
        }
    }

    /// A recording of `length` started now.
    pub fn started(&self, camera: &str, length: Duration, now: Instant) {
        if let Ok(mut ends) = self.ends.lock() {
            ends.insert(camera.to_owned(), now + length);
        }
    }
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, Instant};

    use super::Cooldown;

    #[test]
    fn rests_for_the_pause_after_the_recording_ends() {
        let cooldown = Cooldown::default();
        let start = Instant::now();
        let at = |seconds| start + Duration::from_secs(seconds);
        let pause = Duration::from_secs(60);
        assert!(!cooldown.resting("porta", pause, start));
        cooldown.started("porta", Duration::from_secs(30), start);
        assert!(cooldown.resting("porta", pause, at(89)));
        assert!(!cooldown.resting("porta", pause, at(90)));
        assert!(
            !cooldown.resting("porta", Duration::ZERO, at(1)),
            "no pause"
        );
        assert!(
            !cooldown.resting("letto", pause, at(1)),
            "other cameras are free"
        );
        cooldown.failed("porta");
        assert!(!cooldown.resting("porta", pause, at(1)), "nothing was kept");
    }
}
