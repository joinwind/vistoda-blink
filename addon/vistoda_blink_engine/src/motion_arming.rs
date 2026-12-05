//! Notice arming and disarming done in the Blink app (ADR 0015): one homescreen
//! request a minute that updates only the armed flags.

use std::time::{Duration, Instant};

use serde_json::Value;

use crate::{
    blink_api,
    blink_client::{BlinkClient, BlinkError},
    blink_json::text_or_number,
    blink_model::NetworkState,
    hub::EngineState,
    motion_poller::any_armed,
};

const ARMED_CHECK: Duration = Duration::from_secs(60);

impl BlinkClient {
    /// Update only the armed flags. True when the first system just armed.
    pub async fn refresh_armed(&self) -> Result<bool, BlinkError> {
        let context = self.context().await?;
        let home = self
            .get_json(&context, &blink_api::homescreen(&context.account_id))
            .await?;
        let mut state = self.inner.state.write().await;
        let was_armed = any_armed(&state.networks);
        if apply_armed(&mut state.networks, &home) {
            tracing::info!(
                armed = any_armed(&state.networks),
                "arming change made outside this app noticed"
            );
        }
        Ok(!was_armed && any_armed(&state.networks))
    }
}

/// Sync Module systems report `networks[].armed`; Mini and doorbell systems
/// report their device's `enabled`. A missing field changes nothing. True when
/// a flag changed.
fn apply_armed(networks: &mut [NetworkState], home: &Value) -> bool {
    let sources = [
        ("networks", "id", "armed"),
        ("owls", "network_id", "enabled"),
        ("doorbells", "network_id", "enabled"),
    ];
    let mut changed = false;
    for network in networks {
        let armed = sources.iter().find_map(|(list, id, flag)| {
            home.get(list)?
                .as_array()?
                .iter()
                .find(|item| text_or_number(item, id).as_deref() == Some(network.id.as_str()))?
                .get(flag)?
                .as_bool()
        });
        if armed.is_some() && armed != network.armed {
            network.armed = armed;
            changed = true;
        }
    }
    changed
}

/// While armed the poller runs every few seconds: check once a minute, before
/// it reads events, so a disarm made in the Blink app soon stops motion
/// recordings. No extra request while Blink is rate limiting.
pub async fn check_while_armed(engine: &EngineState, checked: &mut Instant, limited: bool) {
    if limited
        || checked.elapsed() < ARMED_CHECK
        || !any_armed(&engine.client().state().await.networks)
    {
        return;
    }
    *checked = Instant::now();
    if let Err(error) = engine.client().refresh_armed().await {
        tracing::debug!(error = %error.redacted(), "arm state check failed");
    }
}

/// The disarmed wait, checking the arm state every [`ARMED_CHECK`].
pub async fn idle_pause(engine: &EngineState, wait: Duration) {
    let signal = &engine.client().inner.armed_signal;
    let mut left = wait;
    while !left.is_zero() {
        let slice = left.min(ARMED_CHECK);
        if tokio::time::timeout(slice, signal.notified()).await.is_ok() {
            return;
        }
        left -= slice;
        if !left.is_zero() && matches!(engine.client().refresh_armed().await, Ok(true)) {
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::apply_armed;

    #[test]
    fn the_homescreen_updates_only_the_armed_flags() {
        let home = json!({
            "networks": [{"id": 7, "armed": true}, {"id": 8}],
            "owls": [{"network_id": 9, "enabled": true}]
        });
        let mut networks = crate::blink_model::networks(
            &json!({"summary": {"7": {"name": "Casa"}, "8": {"name": "Box", "armed": false}}}),
            &json!({"owls": [{"network_id": 9, "onboarded": true, "enabled": false}]}),
            &std::collections::HashMap::new(),
        );
        assert!(apply_armed(&mut networks, &home));
        assert!(!apply_armed(&mut networks, &home), "nothing new");
        let armed = |networks: &[super::NetworkState], id: &str| {
            networks
                .iter()
                .find(|item| item.id == id)
                .map(|item| item.armed)
        };
        assert_eq!(armed(&networks, "7"), Some(Some(true)));
        assert_eq!(
            armed(&networks, "8"),
            Some(Some(false)),
            "no field, no change"
        );
        assert_eq!(armed(&networks, "9"), Some(Some(true)));
        // Disarming from the Blink app is seen the same way.
        assert!(apply_armed(
            &mut networks,
            &json!({"networks": [{"id": 7, "armed": false}]})
        ));
        assert_eq!(armed(&networks, "7"), Some(Some(false)));
    }
}
