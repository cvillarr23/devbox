//! What goes over the socket: one JSON object per line, a [`Request`] and then its [`Answer`].
//!
//! Every process of the user can reach the socket, an agent's too. So nothing here may act as the user on a
//! gateway: no answer to a prompt, no input for an agent and no message.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

/// Changes when a request or an answer changes its meaning. New methods and fields don't change it.
pub const VERSION: u32 = 1;

/// A longer line is refused.
pub const MAX_LINE: usize = 64 * 1024;

/// Every method the app answers.
pub const METHODS: &[&str] = &[
    "system.ping",
    "system.capabilities",
    "gateway.list",
    "session.list",
    "session.open",
    "session.focus",
    "pane.list",
    "pane.split",
    "pane.close",
    "notify",
];

#[derive(Debug, Deserialize, Serialize)]
pub struct Request {
    /// Comes back in the answer.
    #[serde(default)]
    pub id: Value,
    pub method: String,
    #[serde(default)]
    pub params: Value,
}

/// A method with its params.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(tag = "method", content = "params")]
pub enum Call {
    #[serde(rename = "system.ping")]
    Ping(Nothing),
    #[serde(rename = "system.capabilities")]
    Capabilities(Nothing),
    #[serde(rename = "gateway.list")]
    Gateways(Nothing),
    #[serde(rename = "session.list")]
    Sessions(SessionFilter),
    #[serde(rename = "session.open")]
    Open(Open),
    #[serde(rename = "session.focus")]
    Focus(SessionKey),
    #[serde(rename = "pane.list")]
    Panes(Nothing),
    #[serde(rename = "pane.split")]
    Split(Split),
    #[serde(rename = "pane.close")]
    Close(PaneId),
    #[serde(rename = "notify")]
    Notify(Notice),
}

/// The params of a method that takes none.
#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Nothing {}

#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct SessionFilter {
    /// A gateway's id. Every gateway without it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gateway: Option<String>,
}

/// A session, by what no later session gets again.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct SessionKey {
    /// The gateway's id.
    pub gateway: String,
    pub uid: String,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Open {
    pub gateway: String,
    pub uid: String,
    #[serde(default)]
    pub split: Place,
    /// Also goes to the session and brings the window forward.
    #[serde(default)]
    pub focus: bool,
}

/// Where a session opens: beside or below the focused pane, or in a new tab.
#[derive(Clone, Copy, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Place {
    Right,
    Down,
    #[default]
    Tab,
}

#[derive(Clone, Copy, Debug, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Side {
    Right,
    Down,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Split {
    /// The focused pane without it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pane: Option<String>,
    pub to: Side,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct PaneId {
    pub pane: String,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Notice {
    pub title: String,
    #[serde(default)]
    pub body: String,
}

impl Call {
    /// Reads a request's method and params. A method that takes params can also be called with none.
    pub fn read(method: &str, params: Value) -> Result<Self, Failure> {
        if !METHODS.contains(&method) {
            let message = format!("unknown method: {method}");
            return Err(Failure::new(Code::UnknownMethod, message));
        }
        let params = if params.is_null() { json!({}) } else { params };
        let call = serde_json::from_value(json!({ "method": method, "params": params }));
        call.map_err(|error| Failure::new(Code::BadRequest, format!("{method}: {error}")))
    }
}

/// `result` when it is `ok`, and `error` when it is not.
#[derive(Debug, Deserialize, Serialize)]
pub struct Answer {
    #[serde(default)]
    pub id: Value,
    pub ok: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub result: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<Failure>,
}

impl Answer {
    pub fn new(id: Value, outcome: Result<Value, Failure>) -> Self {
        let ok = outcome.is_ok();
        let (result, error) = match outcome {
            Ok(result) => (Some(result), None),
            Err(error) => (None, Some(error)),
        };
        Self {
            id,
            ok,
            result,
            error,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Failure {
    pub code: Code,
    /// For people.
    pub message: String,
}

impl Failure {
    pub fn new(code: Code, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Code {
    /// The line is no request, or its params are wrong.
    BadRequest,
    UnknownMethod,
    /// No such gateway, session or pane.
    NotFound,
    /// The tab has as many panes as it can.
    Full,
    /// The window has not loaded yet.
    NotReady,
    /// The window didn't answer.
    Timeout,
    /// Too many connections are open.
    Busy,
    /// The command says this one itself: no app listens, or it can't be reached.
    NotRunning,
    /// One that a newer app sends.
    #[serde(other)]
    Other,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct System {
    pub app: String,
    pub protocol: u32,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Capabilities {
    pub app: String,
    pub protocol: u32,
    pub methods: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Gateways {
    pub gateways: Vec<Gateway>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Gateway {
    pub id: String,
    pub label: String,
    /// Such as `connected` or `offline`.
    pub status: String,
    /// `null` until the gateway has answered.
    pub version: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Sessions {
    pub sessions: Vec<Session>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Session {
    /// The gateway's id. With `uid` it names the session: a later session can have the same name.
    pub gateway: String,
    pub uid: String,
    pub name: String,
    pub title: String,
    pub state: String,
    /// How much it needs the user, and why.
    pub level: Option<String>,
    pub reason: Option<String>,
    pub branch: String,
    pub prs: Vec<PullRequest>,
    pub prompts: Vec<Prompt>,
    /// The gateway is out of reach, so this is what it said last.
    pub stale: bool,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct PullRequest {
    /// Such as `owner/repo#7`.
    #[serde(rename = "ref")]
    pub reference: String,
    pub url: String,
    pub title: String,
    pub state: String,
    pub draft: bool,
}

/// That a session asks something, without what it asks: the text can hold code, paths and secrets.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Prompt {
    pub id: String,
    #[serde(rename = "type")]
    pub kind: String,
    pub agent: String,
    /// In epoch seconds.
    pub created_at: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Panes {
    pub panes: Vec<Pane>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Pane {
    pub id: String,
    pub tab: String,
    /// `null` for an empty pane or a Browser pane.
    pub session: Option<PaneSession>,
    /// Whether it is the one that keys go to when the user is in the window.
    pub focused: bool,
    /// False in another tab, behind a zoomed pane, and while the Overview or Settings covers the panes.
    pub on_screen: bool,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct PaneSession {
    pub gateway: String,
    pub uid: String,
    pub title: String,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Opened {
    pub pane: Pane,
    /// The session had this pane already, and stayed in it.
    pub existing: bool,
}

/// The new pane of a split.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Added {
    pub pane: Pane,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Notified {
    /// Whether it went to the system's notifications.
    pub shown: bool,
    /// Why it was not shown.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The list is written out here so that nobody adds a method without reading why some are missing.
    #[test]
    fn the_methods_are_these_and_none_acts_as_the_user() {
        let known = [
            "system.ping",
            "system.capabilities",
            "gateway.list",
            "session.list",
            "session.open",
            "session.focus",
            "pane.list",
            "pane.split",
            "pane.close",
            "notify",
        ];
        assert_eq!(METHODS, known);
    }

    #[test]
    fn every_method_in_the_list_is_a_call() {
        let params = [
            json!({}),
            json!({"title": "Built"}),
            json!({"gateway": "g1", "uid": "u1"}),
            json!({"to": "right"}),
            json!({"pane": "p1"}),
        ];
        for method in METHODS {
            let mut reads = params
                .iter()
                .map(|params| Call::read(method, params.clone()));
            let read = reads.find_map(Result::ok).expect(method);
            assert_eq!(serde_json::to_value(read).unwrap()["method"], *method);
        }
    }

    #[test]
    fn a_wrong_request_says_what_is_wrong() {
        let code = |method, params| Call::read(method, params).unwrap_err();
        assert_eq!(code("prompt.answer", json!({})).code, Code::UnknownMethod);
        let typo = code("session.list", json!({"gatway": "g1"}));
        assert_eq!(typo.code, Code::BadRequest);
        assert!(typo.message.contains("gatway"), "{}", typo.message);
        assert_eq!(code("notify", Value::Null).code, Code::BadRequest);
    }

    #[test]
    fn a_code_from_a_newer_app_can_be_read() {
        let failure = json!({"code": "too-loud", "message": "Hush"});
        let failure: Failure = serde_json::from_value(failure).unwrap();
        assert_eq!(failure, Failure::new(Code::Other, "Hush"));
    }
}
