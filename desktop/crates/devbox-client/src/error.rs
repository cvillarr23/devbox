//! What can go wrong, and how an answer of the gateway becomes one of these.

use serde_json::Value;

/// The most characters of a reason that an error keeps.
const REASON_LIMIT: usize = 300;

/// Why a call failed. No variant ever holds the access token.
#[derive(Clone, Debug, PartialEq, thiserror::Error)]
#[non_exhaustive]
pub enum Error {
    /// 401: the credential is missing or wrong.
    #[error("the gateway refused the credential")]
    Unauthorized,
    /// 403: the caller may not do this.
    #[error("refused: {reason}")]
    Refused { reason: String },
    /// 404. `successor` is the session that took over from the one asked for.
    #[error("not found")]
    NotFound { successor: Option<String> },
    /// 409: the state changed since it was read. `body` has the current state.
    #[error("the state changed in the meantime")]
    Stale { body: Value },
    /// 423: the user is typing in that terminal, or somebody else is answering.
    #[error("busy: {reason}")]
    Busy { reason: String },
    /// 501: the helper on the remote target can't do this yet.
    #[error("the target's helper is too old: {reason}")]
    HelperTooOld { reason: String },
    /// 503: `target offline`, a session that is not connected, or too many streams.
    #[error("unavailable: {reason}")]
    Unavailable {
        reason: String,
        /// What an answer had typed before it stopped. `None` when the gateway doesn't say.
        typed: Option<Vec<String>>,
    },
    /// Every other 4xx and 5xx.
    #[error("the gateway answered {status}: {error}")]
    Api { status: u16, error: String },
    /// No connection, a TLS failure or a timeout.
    #[error("network: {reason}")]
    Network { reason: String },
    /// A redirect, or an answer that isn't the API's: something else is at that address.
    #[error("there is no devbox gateway at this address")]
    NotAGateway,
    /// The address sends a browser on to `host`, such as a login page. Only [`probe`](crate::probe) tells
    /// this apart from [`Error::NotAGateway`].
    #[error("the address redirects to {host}")]
    Redirected { host: String },
    /// The gateway is too old for this: its `features` don't list `feature`.
    #[error("the gateway does not have the feature {feature}")]
    MissingFeature { feature: String },
    /// The terminal or the viewers connection that this was for has ended.
    #[error("the connection has ended")]
    Closed,
    /// Refused by this crate, before anything was sent.
    #[error("invalid: {reason}")]
    Invalid { reason: String },
}

impl Error {
    pub(crate) fn invalid(reason: impl Into<String>) -> Self {
        Self::Invalid {
            reason: reason.into(),
        }
    }

    pub(crate) fn network(reason: impl Into<String>) -> Self {
        Self::Network {
            reason: reason.into(),
        }
    }

    /// The error for an answer that isn't a success. `body` must not hold the token any more.
    pub(crate) fn from_answer(status: u16, body: &str) -> Self {
        let json = serde_json::from_str::<Value>(body).ok();
        let reason = || reason(status, json.as_ref(), body);
        match status {
            300..=399 => Self::NotAGateway,
            401 => Self::Unauthorized,
            403 => Self::Refused { reason: reason() },
            404 => Self::NotFound {
                successor: json.as_ref().and_then(successor),
            },
            409 => Self::Stale {
                body: json.unwrap_or_else(|| Value::String(plain(body))),
            },
            423 => Self::Busy { reason: reason() },
            501 => Self::HelperTooOld { reason: reason() },
            503 => Self::Unavailable {
                reason: reason(),
                typed: json.as_ref().and_then(typed),
            },
            _ => Self::Api {
                status,
                error: reason(),
            },
        }
    }
}

fn successor(body: &Value) -> Option<String> {
    let name = body.get("successor")?.as_str()?;
    (!name.is_empty()).then(|| name.to_owned())
}

fn typed(body: &Value) -> Option<Vec<String>> {
    serde_json::from_value(body.get("typed")?.clone()).ok()
}

/// What the gateway said, from a JSON body or a plain one. `reason` comes before `error`, because a busy
/// session answers `{"error": "busy", "reason": "the user is typing"}`.
fn reason(status: u16, json: Option<&Value>, body: &str) -> String {
    let said = ["reason", "error"]
        .iter()
        .find_map(|key| json?.get(key)?.as_str());
    let text = match said {
        Some(text) => shorten(text),
        None => plain(body),
    };
    if text.is_empty() {
        format!("HTTP {status}")
    } else {
        text
    }
}

/// A plain-text body, or nothing for a page: a proxy's error page is no reason to show.
fn plain(body: &str) -> String {
    if body.trim_start().starts_with('<') {
        String::new()
    } else {
        shorten(body)
    }
}

fn shorten(text: &str) -> String {
    text.trim().chars().take(REASON_LIMIT).collect()
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn text(value: &str) -> String {
        value.to_owned()
    }

    #[test]
    fn json_answers_follow_the_table() {
        let answer = |status, body: Value| Error::from_answer(status, &body.to_string());
        let said = json!({"error": "no"});
        assert_eq!(answer(401, said.clone()), Error::Unauthorized);
        assert_eq!(
            answer(403, said.clone()),
            Error::Refused { reason: text("no") }
        );
        assert_eq!(
            answer(404, json!({"error": "gone", "successor": "billing-2"})),
            Error::NotFound {
                successor: Some(text("billing-2"))
            }
        );
        let stale = json!({"error": "stale", "prompt": null, "reason": "prompt changed"});
        assert_eq!(answer(409, stale.clone()), Error::Stale { body: stale });
        assert_eq!(
            answer(423, json!({"error": "busy", "reason": "typing"})),
            Error::Busy {
                reason: text("typing")
            }
        );
        assert_eq!(
            answer(501, said.clone()),
            Error::HelperTooOld { reason: text("no") }
        );
        assert_eq!(
            answer(503, json!({"error": "target offline"})),
            Error::Unavailable {
                reason: text("target offline"),
                typed: None,
            }
        );
        assert_eq!(
            answer(503, json!({"error": "no such pane", "typed": ["1"]})),
            Error::Unavailable {
                reason: text("no such pane"),
                typed: Some(vec![text("1")]),
            }
        );
        for status in [400, 415, 500, 502] {
            assert_eq!(
                answer(status, said.clone()),
                Error::Api {
                    status,
                    error: text("no")
                }
            );
        }
    }

    #[test]
    fn plain_answers_follow_the_table() {
        assert_eq!(Error::from_answer(401, "no"), Error::Unauthorized);
        assert_eq!(
            Error::from_answer(403, "Origin mismatch\n"),
            Error::Refused {
                reason: text("Origin mismatch")
            }
        );
        assert_eq!(
            Error::from_answer(404, "404: Not Found"),
            Error::NotFound { successor: None }
        );
        assert_eq!(
            Error::from_answer(409, "changed"),
            Error::Stale {
                body: json!("changed")
            }
        );
        assert_eq!(
            Error::from_answer(503, ""),
            Error::Unavailable {
                reason: text("HTTP 503"),
                typed: None,
            }
        );
    }

    #[test]
    fn a_redirect_is_not_a_gateway() {
        assert_eq!(Error::from_answer(302, ""), Error::NotAGateway);
    }

    #[test]
    fn pages_are_dropped_and_long_reasons_cut() {
        assert_eq!(
            Error::from_answer(502, "\n<html><body>Bad gateway</body></html>"),
            Error::Api {
                status: 502,
                error: text("HTTP 502")
            }
        );
        let Error::Api { error, .. } = Error::from_answer(500, &"é".repeat(1000)) else {
            panic!("not an Api error");
        };
        assert_eq!(error.chars().count(), REASON_LIMIT);
    }
}
