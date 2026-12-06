use thiserror::Error;

use crate::{credentials::StoreError, oauth::OAuthError};

#[derive(Debug, Error)]
pub enum BlinkError {
    #[error("provider is not enrolled")]
    NotEnrolled,
    #[error("Blink authentication failed")]
    Authentication,
    #[error("Blink cloud transport failed: {0}")]
    Transport(#[from] reqwest::Error),
    #[error("Blink credential storage failed: {0}")]
    Store(#[from] StoreError),
    #[error("Blink OAuth failed: {0}")]
    OAuth(#[from] OAuthError),
    #[error("Blink returned an invalid response")]
    InvalidResponse,
    #[error("Blink camera does not exist")]
    CameraNotFound,
    #[error("Blink network does not exist")]
    NetworkNotFound,
    #[error("Blink program does not exist")]
    ProgramNotFound,
    #[error("Blink command timed out")]
    CommandTimeout,
    #[error("Blink rejected the command")]
    CommandFailed,
    #[error("Blink media exceeded its safety limit")]
    MediaTooLarge,
    #[error("camera settings are not supported for this device")]
    SettingsUnsupported,
    #[error("camera setting value is invalid")]
    InvalidSetting,
    #[error("camera settings changed before the update")]
    SettingsConflict,
    #[error("camera setting verification failed")]
    SettingsVerification,
    #[error("local storage operation is invalid for the current support")]
    InvalidStorageOperation,
}

impl BlinkError {
    /// HTTP status of a rejected cloud request, when the failure was one.
    pub(crate) fn http_status(&self) -> Option<reqwest::StatusCode> {
        match self {
            Self::Transport(error) => error.status(),
            _ => None,
        }
    }

    /// Blink answered 404: the thing asked about does not exist.
    pub(crate) fn is_not_found(&self) -> bool {
        self.http_status() == Some(reqwest::StatusCode::NOT_FOUND)
    }

    /// Blink answers 400 (or 404) to a Sync Module that has no local storage or no USB
    /// drive. That is an answer ("nothing here"), not a failure of the cloud.
    pub(crate) fn is_no_local_storage(&self) -> bool {
        matches!(self.http_status(),
            Some(status) if status == reqwest::StatusCode::BAD_REQUEST
                || status == reqwest::StatusCode::NOT_FOUND)
    }

    /// Blink answers HTTP 429, or 403 outside the OAuth refresh, when a client
    /// polls too often (ADR 0015).
    pub(crate) fn is_rate_limited(&self) -> bool {
        matches!(self, Self::Transport(error) if error.status().is_some_and(|status| {
            status == reqwest::StatusCode::TOO_MANY_REQUESTS || status == reqwest::StatusCode::FORBIDDEN
        }))
    }

    /// Text safe for logs and `/v1/motion`: reqwest errors render their URL,
    /// which carries account, network and Sync Module IDs, so transport
    /// failures are reduced to the endpoint class, status and failure kind.
    pub fn redacted(&self) -> String {
        match self {
            Self::Transport(error) => {
                let endpoint = error.url().map_or("provider", |url| {
                    crate::blink_http::endpoint_class(url.path())
                });
                format!(
                    "Blink cloud request failed ({})",
                    transport_detail(endpoint, error)
                )
            }
            Self::OAuth(OAuthError::Transport(error)) => {
                format!(
                    "Blink OAuth request failed ({})",
                    transport_detail("oauth", error)
                )
            }
            other => other.to_string(),
        }
    }

    /// Only a rejected refresh grant needs a new sign-in; transport failures
    /// and unexpected token-endpoint answers stay retryable cloud errors.
    pub(crate) fn from_refresh(error: OAuthError) -> Self {
        match error {
            OAuthError::InvalidCredentials => Self::Authentication,
            other => Self::OAuth(other),
        }
    }
}

/// Turns the "no local storage" answer into `None`; every other error stays an error.
pub fn present_local_storage<T>(answer: Result<T, BlinkError>) -> Result<Option<T>, BlinkError> {
    match answer {
        Ok(value) => Ok(Some(value)),
        Err(error) if error.is_no_local_storage() => {
            tracing::debug!("Blink Sync Module has no local storage");
            Ok(None)
        }
        Err(error) => Err(error),
    }
}

fn transport_detail(endpoint: &str, error: &reqwest::Error) -> String {
    if let Some(status) = error.status() {
        return format!("endpoint={endpoint}, status={}", status.as_u16());
    }
    let kind = if error.is_timeout() {
        "timeout"
    } else if error.is_connect() {
        "connect"
    } else if error.is_decode() {
        "decode"
    } else if error.is_body() {
        "body"
    } else if error.is_redirect() {
        "redirect"
    } else {
        "request"
    };
    format!("endpoint={endpoint}, kind={kind}")
}

#[cfg(test)]
mod tests {
    use super::{BlinkError, present_local_storage};
    use crate::oauth::OAuthError;

    #[allow(clippy::expect_used)] // A hand-made test response cannot fail to build.
    fn rejected(status: u16) -> BlinkError {
        let response = reqwest::Response::from(
            axum::http::Response::builder()
                .status(status)
                .body("")
                .expect("a valid test response"),
        );
        BlinkError::Transport(response.error_for_status().expect_err("an error status"))
    }

    #[test]
    fn a_sync_module_without_local_storage_is_not_a_failure() {
        assert!(rejected(400).is_no_local_storage());
        assert!(rejected(404).is_no_local_storage());
        assert!(!rejected(500).is_no_local_storage());
        assert!(!rejected(429).is_no_local_storage());
        assert!(!BlinkError::Authentication.is_no_local_storage());
        assert_eq!(
            rejected(409).http_status(),
            Some(reqwest::StatusCode::CONFLICT)
        );
        assert_eq!(BlinkError::InvalidResponse.http_status(), None);
    }

    #[test]
    fn listing_skips_a_module_without_local_storage_and_keeps_real_errors() {
        assert!(matches!(present_local_storage(Ok(1)), Ok(Some(1))));
        assert!(matches!(
            present_local_storage::<()>(Err(rejected(400))),
            Ok(None)
        ));
        assert!(present_local_storage::<()>(Err(rejected(500))).is_err());
        assert!(present_local_storage::<()>(Err(rejected(429))).is_err());
        assert!(present_local_storage::<()>(Err(BlinkError::Authentication)).is_err());
    }

    #[tokio::test]
    async fn redacted_transport_errors_never_carry_the_url() {
        // Port 9 on loopback refuses the connection without leaving the host.
        let url = "http://127.0.0.1:9/api/v1/accounts/85085/media/changed?since=x";
        let Err(error) = reqwest::get(url).await else {
            return;
        };
        let error = BlinkError::Transport(error);
        assert!(error.to_string().contains("85085"));
        let redacted = error.redacted();
        assert!(!redacted.contains("85085") && !redacted.contains("127.0.0.1"));
        assert!(redacted.contains("endpoint=media"), "{redacted}");
        assert_eq!(
            BlinkError::InvalidResponse.redacted(),
            "Blink returned an invalid response"
        );
    }

    #[test]
    fn only_a_rejected_refresh_grant_is_an_authentication_failure() {
        assert!(matches!(
            BlinkError::from_refresh(OAuthError::InvalidCredentials),
            BlinkError::Authentication
        ));
        assert!(matches!(
            BlinkError::from_refresh(OAuthError::Unexpected),
            BlinkError::OAuth(_)
        ));
    }
}
