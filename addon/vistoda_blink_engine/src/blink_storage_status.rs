use std::time::Instant;

use serde::Serialize;
use serde_json::Value;

use crate::{
    blink_api,
    blink_client::{BlinkClient, BlinkError, RequestContext},
    blink_error::present_local_storage,
    blink_storage::{LocalStorageStatus, storage_status},
};

/// Status-only view used for the native 30-second refresh. Unlike the
/// inventory it never asks the Sync Module to rebuild its USB manifest.
#[derive(Debug, Serialize)]
pub struct LocalStorageSummary {
    pub network_id: String,
    pub network_name: String,
    pub sync_module_id: String,
    pub sync_module_firmware: Option<String>,
    pub sync_module_status: Option<String>,
    pub status: LocalStorageStatus,
}

impl BlinkClient {
    /// Raw status of one Sync Module; `None` when it has no local storage. The automatic
    /// refresh trusts a recent "no USB drive"; `forced` (a user's reload) asks Blink again.
    pub(crate) async fn usb_status(
        &self,
        context: &RequestContext,
        network: &str,
        sync: &str,
        forced: bool,
    ) -> Result<Option<Value>, BlinkError> {
        if !forced && (self.inner.no_usb.lock().await).is_absent(sync, Instant::now()) {
            return Ok(None);
        }
        let path = blink_api::local_storage_status(&context.account_id, network, sync);
        let answer = present_local_storage(self.get_json(context, &path).await)?;
        let mut memory = self.inner.no_usb.lock().await;
        match answer {
            Some(_) => memory.note_present(sync),
            None => memory.note_absent(sync, Instant::now()),
        }
        Ok(answer)
    }

    pub async fn local_storage_statuses(&self) -> Result<Vec<LocalStorageSummary>, BlinkError> {
        let context = self.context().await?;
        let mut result = Vec::new();
        let mut failure = None;
        for network in self.state().await.networks {
            let Some(sync) = network.sync_module_id.clone() else {
                continue;
            };
            // One Sync Module without USB support or a transient error must not
            // hide the others; authentication failures still propagate. No USB drive
            // is the normal state of many accounts: report "nothing", do not fail.
            let raw = match self.usb_status(&context, &network.id, &sync, false).await {
                Ok(Some(raw)) => raw,
                Ok(None) => continue,
                Err(error @ (BlinkError::Authentication | BlinkError::OAuth(_))) => {
                    return Err(error);
                }
                Err(error) => {
                    tracing::warn!(error = %error.redacted(),
                        "Blink USB status unavailable for one Sync Module");
                    failure = Some(error);
                    continue;
                }
            };
            result.push(LocalStorageSummary {
                network_id: network.id,
                network_name: network.name,
                sync_module_id: sync,
                sync_module_firmware: network.firmware,
                sync_module_status: network.status,
                status: storage_status(&raw),
            });
        }
        match failure {
            Some(error) if result.is_empty() => Err(error),
            _ => Ok(result),
        }
    }
}
