//! What can go wrong, in the form the page gets. The page has the wording (`ui/gateways/`).

use devbox_client::Error;
use serde::Serialize;

/// The first release with everything the app needs: `events-stream` since 0.32.45, `terminal-uid` since this.
pub const NEEDED_VERSION: &str = "0.32.89";

/// No variant ever holds a token.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum Problem {
    /// The gateway refused the token.
    Unauthorized,
    /// Something else is at that address.
    NotAGateway,
    /// The address leads to a login page on `host`.
    Redirected {
        host: String,
    },
    Network {
        reason: String,
    },
    /// The gateway answered with an error.
    Gateway {
        reason: String,
    },
    /// The session changed since the page read it.
    Stale,
    /// The session ended before the request reached it.
    Ended,
    /// The address or the token can't be used.
    Invalid {
        reason: String,
    },
    /// The gateway needs an update to `needs` or later.
    TooOld {
        needs: &'static str,
    },
    /// The same address is in the list as `label`.
    AlreadyAdded {
        label: String,
    },
    /// The gateway is not in the list any more.
    Removed,
    /// `gateways.toml` can't be read or written.
    File {
        reason: String,
    },
    /// The gateway is removed, but its token is still in the keychain.
    TokenLeft {
        reason: String,
    },
}

impl From<Error> for Problem {
    fn from(error: Error) -> Self {
        match error {
            Error::Unauthorized => Self::Unauthorized,
            Error::NotAGateway => Self::NotAGateway,
            Error::Stale { .. } => Self::Stale,
            Error::Redirected { host } => Self::Redirected { host },
            Error::Network { reason } => Self::Network { reason },
            Error::Invalid { reason } => Self::Invalid { reason },
            Error::MissingFeature { .. } => Self::TooOld {
                needs: NEEDED_VERSION,
            },
            other => Self::Gateway {
                reason: other.to_string(),
            },
        }
    }
}
