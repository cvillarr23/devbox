//! The calls. The table in the [crate's documentation](crate) lists each with its route.

use std::collections::BTreeMap;
use std::time::Duration;

use reqwest::Method;
use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use url::Url;

use crate::error::Error;
use crate::gateway::{Answer, Gateway};
use crate::model::{
    Attention, Browser, Delivery, Environment, Info, Lease, Link, Message, MessageKind, Session,
    Spawned, Status, Workflow,
};

const TIMEOUT: Duration = Duration::from_secs(30);
/// The gateway gives a remote target 60 s to type an answer. Stopping sooner would report a failure for
/// an answer that was delivered.
const TYPE_TIMEOUT: Duration = Duration::from_secs(75);
/// Starting or ending a session can reach a remote target and wait for programs there.
const SESSION_TIMEOUT: Duration = Duration::from_secs(180);

/// A session to create. Only `name` is needed.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct NewSession {
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub environment: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cwd: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub description: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub color: Option<String>,
}

/// A session to start with an agent in it. Everything has a default at the gateway.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct SpawnRequest {
    /// `claude` or `codex`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub agent: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub environment: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cwd: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub effort: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub permission_mode: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub provider: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub prompt: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub issue: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub workflow: Option<Workflow>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub auto_nudge: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub auto_approve_plans: Option<bool>,
    /// The session that the new one becomes a child of.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub parent: Option<String>,
}

/// What the user does about a session that asks for attention.
#[derive(Clone, Debug, PartialEq)]
pub enum AttentionAction {
    Dismiss,
    Snooze(Snooze),
    Seen,
    Unseen,
    /// `None` lets the gateway work it out again.
    Workflow(Option<Workflow>),
}

/// How long a session stays quiet.
#[derive(Clone, Debug, PartialEq)]
pub enum Snooze {
    /// `30m`, `1h`, `2d` or `tomorrow`.
    For(String),
    /// Epoch seconds.
    Until(f64),
    NextEvent,
}

impl AttentionAction {
    fn body(&self) -> Value {
        match self {
            Self::Dismiss => json!({"action": "dismiss"}),
            Self::Snooze(Snooze::For(time)) => json!({"action": "snooze", "for": time}),
            Self::Snooze(Snooze::Until(time)) => json!({"action": "snooze", "for": time}),
            Self::Snooze(Snooze::NextEvent) => json!({"action": "snooze", "next_event": true}),
            Self::Seen => json!({"action": "seen"}),
            Self::Unseen => json!({"action": "unseen"}),
            Self::Workflow(Some(workflow)) => json!({"action": "workflow", "workflow": workflow}),
            Self::Workflow(None) => json!({"action": "workflow", "workflow": "auto"}),
        }
    }
}

/// The user's answer to a prompt.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(untagged)]
pub enum PromptAnswer {
    /// One of the prompt's `choices`, by id, with a note when it takes one.
    Choice {
        choice: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        text: Option<String>,
    },
    /// An answer to each question, by its text.
    Answers {
        answers: BTreeMap<String, QuestionAnswer>,
    },
    /// A line for an agent that waits for input.
    Text { text: String },
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(untagged)]
pub enum QuestionAnswer {
    Label(String),
    /// For a question that takes several.
    Labels(Vec<String>),
    /// The user's own words.
    Text {
        text: String,
    },
}

/// A message from the user to a session's agent.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct NewMessage {
    pub kind: MessageKind,
    pub body: String,
    /// `pm` (the default: the session itself), `children` or a session's name.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub to: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub to_pane: Option<String>,
    /// `urgent` or `quiet`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub urgency: Option<String>,
}

/// What became of a link that this viewer claimed.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum LinkOutcome {
    Opened,
    Blocked,
    Dismissed,
}

impl Gateway {
    /// Whether a gateway answers at all. Needs no credential.
    pub async fn healthz(&self) -> Result<(), Error> {
        let health: Value = self.get(self.url(&["healthz"])?).await?;
        match health["ok"] {
            Value::Bool(true) => Ok(()),
            _ => Err(Error::NotAGateway),
        }
    }

    /// The gateway's version and features. Call it first.
    pub async fn info(&self) -> Result<Info, Error> {
        let info: Info = self.get(self.url(&["api", "info"])?).await?;
        self.remember(Some(info.clone()));
        Ok(info)
    }

    pub async fn sessions(&self) -> Result<Vec<Session>, Error> {
        self.get(self.url(&["api", "sessions"])?).await
    }

    pub async fn session(&self, name: &str) -> Result<Session, Error> {
        self.get(self.session_url(name, &[])?).await
    }

    /// Creates a session without an agent. A name that exists is refused; see [`Gateway::reconnect`].
    pub async fn create(&self, session: &NewSession) -> Result<Session, Error> {
        let url = self.url(&["api", "sessions"])?;
        self.post(url, &json!(session), SESSION_TIMEOUT).await
    }

    /// Starts a session with an agent in it.
    pub async fn spawn(&self, request: &SpawnRequest) -> Result<Spawned, Error> {
        let url = self.url(&["api", "spawn"])?;
        self.post(url, &json!(request), SESSION_TIMEOUT).await
    }

    /// Connects a session again. One that is connected is refused without `force`.
    pub async fn reconnect(&self, name: &str, force: bool) -> Result<Session, Error> {
        let url = self.session_url(name, &["reconnect"])?;
        self.post(url, &json!({"force": force}), SESSION_TIMEOUT)
            .await
    }

    /// Ends a session and everything that runs in it.
    pub async fn kill(&self, name: &str) -> Result<(), Error> {
        let url = self.session_url(name, &[])?;
        let answer = self
            .send(Method::DELETE, url, None, SESSION_TIMEOUT)
            .await?;
        match answer.status {
            204 => Ok(()),
            200..=299 => Err(Error::NotAGateway),
            status => Err(Error::from_answer(status, &answer.body)),
        }
    }

    /// With `base_rev`, the `rev` of the attention that the user saw, a newer one is [`Error::Stale`].
    pub async fn attention(
        &self,
        name: &str,
        action: &AttentionAction,
        base_rev: Option<u64>,
    ) -> Result<Attention, Error> {
        let mut body = action.body();
        set(&mut body, "base_rev", base_rev);
        let url = self.session_url(name, &["attention"])?;
        let answer = self.post(url, &body, TIMEOUT).await?;
        field(answer, "attention")
    }

    /// One widget of the session, such as `needs`, as the gateway sends it.
    pub async fn widget(&self, name: &str, id: &str) -> Result<Value, Error> {
        self.get(self.session_url(name, &["widgets", id])?).await
    }

    /// Marks the session as viewed.
    pub async fn ack(&self, name: &str) -> Result<Status, Error> {
        let url = self.session_url(name, &["status", "ack"])?;
        self.post(url, &json!({}), TIMEOUT).await
    }

    /// Answers a prompt. [`Error::Stale`] when it changed in the meantime: nothing was typed then. `via_pm`
    /// is the PM session whose page the user answered from.
    pub async fn answer(
        &self,
        name: &str,
        prompt_id: &str,
        answer: &PromptAnswer,
        via_pm: Option<&str>,
    ) -> Result<(), Error> {
        let mut body = json!(answer);
        set(&mut body, "via_pm", via_pm);
        let url = self.session_url(name, &["prompts", prompt_id, "answer"])?;
        let _: Value = self.post(url, &body, TYPE_TIMEOUT).await?;
        Ok(())
    }

    /// Types one line into an idle agent, the first one unless `pane` names another.
    pub async fn input(
        &self,
        name: &str,
        text: &str,
        pane: Option<&str>,
        via_pm: Option<&str>,
    ) -> Result<(), Error> {
        let mut body = json!({"text": text});
        set(&mut body, "pane", pane);
        set(&mut body, "via_pm", via_pm);
        let url = self.session_url(name, &["input"])?;
        let _: Value = self.post(url, &body, TYPE_TIMEOUT).await?;
        Ok(())
    }

    pub async fn send_message(
        &self,
        name: &str,
        message: &NewMessage,
    ) -> Result<Vec<Delivery>, Error> {
        let url = self.session_url(name, &["messages"])?;
        let answer = self.post(url, &json!(message), TIMEOUT).await?;
        field(answer, "delivered")
    }

    /// The messages between the session and `with`, or the user when that is `None`.
    pub async fn messages(&self, name: &str, with: Option<&str>) -> Result<Vec<Message>, Error> {
        let mut url = self.session_url(name, &["messages"])?;
        if let Some(with) = with {
            url.query_pairs_mut().append_pair("with", with);
        }
        field(self.get(url).await?, "messages")
    }

    pub async fn environments(&self) -> Result<Vec<Environment>, Error> {
        self.get(self.url(&["api", "environments"])?).await
    }

    /// `GET /api/environments`, as the gateway sends it.
    pub async fn environments_json(&self) -> Result<Value, Error> {
        self.get(self.url(&["api", "environments"])?).await
    }

    /// `GET /api/providers?keys=0`, as the gateway sends it.
    pub async fn providers_json(&self) -> Result<Value, Error> {
        let mut url = self.url(&["api", "providers"])?;
        url.query_pairs_mut().append_pair("keys", "0");
        self.get(url).await
    }

    /// `GET /api/providers/{provider}/models`, as the gateway sends it.
    pub async fn provider_models(
        &self,
        provider: &str,
        agent: &str,
        environment: &str,
    ) -> Result<Value, Error> {
        let mut url = self.url(&["api", "providers", provider, "models"])?;
        url.query_pairs_mut()
            .append_pair("agent", agent)
            .append_pair("environment", environment);
        self.get(url).await
    }

    /// `GET /api/providers/{provider}/spend`, as the gateway sends it.
    pub async fn provider_spend(&self, provider: &str, environment: &str) -> Result<Value, Error> {
        let mut url = self.url(&["api", "providers", provider, "spend"])?;
        url.query_pairs_mut()
            .append_pair("environment", environment);
        self.get(url).await
    }

    /// The links that wait in a session. Only an `active` viewer can claim one, and being active takes nothing
    /// from the others.
    pub async fn links(&self, name: &str, viewer: &str, active: bool) -> Result<Vec<Link>, Error> {
        let mut url = self.session_url(name, &["links"])?;
        url.query_pairs_mut()
            .append_pair("viewer", viewer)
            .append_pair("active", if active { "1" } else { "0" });
        field(self.get(url).await?, "links")
    }

    /// Claims a link for 30 seconds and gives its address, or `None` when another viewer has it. `viewer`
    /// is an id that the caller picks and keeps.
    pub async fn claim_link(
        &self,
        name: &str,
        id: &str,
        viewer: &str,
    ) -> Result<Option<String>, Error> {
        let url = self.session_url(name, &["links", "claim"])?;
        let body = json!({"id": id, "viewer": viewer});
        let answer: Value = self.post(url, &body, TIMEOUT).await?;
        if answer["claimed"] == true {
            field(answer, "url").map(Some)
        } else {
            Ok(None)
        }
    }

    pub async fn ack_link(
        &self,
        name: &str,
        id: &str,
        viewer: &str,
        outcome: LinkOutcome,
    ) -> Result<(), Error> {
        let url = self.session_url(name, &["links", "ack"])?;
        let body = json!({"id": id, "viewer": viewer, "status": outcome});
        let _: Value = self.post(url, &body, TIMEOUT).await?;
        Ok(())
    }

    /// Whether the gateway's own browser runs.
    pub async fn browser(&self) -> Result<Browser, Error> {
        self.get(self.url(&["api", "browser"])?).await
    }

    /// Starts the gateway's browser. One that runs is left alone.
    pub async fn start_browser(&self) -> Result<Browser, Error> {
        let url = self.url(&["api", "browser"])?;
        self.post(url, &json!({}), SESSION_TIMEOUT).await
    }

    /// Stops the gateway's browser for everybody who uses it.
    pub async fn stop_browser(&self) -> Result<Browser, Error> {
        let url = self.url(&["api", "browser"])?;
        read(self.send(Method::DELETE, url, None, TIMEOUT).await?)
    }

    /// Shows a port that the session listens on in the gateway's browser, and starts that when needed. The
    /// gateway refuses a port that isn't the session's.
    pub async fn open_port(&self, name: &str, port: u16) -> Result<(), Error> {
        let url = self.session_url(name, &["ports", &port.to_string(), "open"])?;
        let _: Value = self.post(url, &json!({}), SESSION_TIMEOUT).await?;
        Ok(())
    }

    /// Keeps devbox from typing into the session for 15 seconds. Call it at most every 5 seconds while the
    /// user types. `holder` is an id that the caller picks for each terminal.
    pub async fn typing(&self, name: &str, holder: &str) -> Result<Lease, Error> {
        let url = self.session_url(name, &["typing"])?;
        self.post(url, &json!({"holder": holder}), TIMEOUT).await
    }

    /// Gives the lease back early. False when `holder` didn't have it.
    pub async fn release_typing(&self, name: &str, holder: &str) -> Result<bool, Error> {
        let url = self.session_url(name, &["typing", "release"])?;
        let answer = self.post(url, &json!({"holder": holder}), TIMEOUT).await?;
        field(answer, "released")
    }

    fn session_url(&self, name: &str, rest: &[&str]) -> Result<Url, Error> {
        self.url(&[&["api", "sessions", name], rest].concat())
    }

    async fn get<T: DeserializeOwned>(&self, url: Url) -> Result<T, Error> {
        read(self.send(Method::GET, url, None, TIMEOUT).await?)
    }

    async fn post<T: DeserializeOwned>(
        &self,
        url: Url,
        body: &Value,
        timeout: Duration,
    ) -> Result<T, Error> {
        read(self.send(Method::POST, url, Some(body), timeout).await?)
    }
}

/// The value of a successful answer. One that isn't the JSON of the API comes from something else.
fn read<T: DeserializeOwned>(answer: Answer) -> Result<T, Error> {
    match answer.status {
        200..=299 => serde_json::from_str(&answer.body).map_err(|_| Error::NotAGateway),
        status => Err(Error::from_answer(status, &answer.body)),
    }
}

/// One field of an answer that wraps the value the caller wants.
fn field<T: DeserializeOwned>(mut answer: Value, key: &str) -> Result<T, Error> {
    let value = answer.get_mut(key).map(Value::take);
    serde_json::from_value(value.unwrap_or_default()).map_err(|_| Error::NotAGateway)
}

fn set(body: &mut Value, key: &str, value: Option<impl Into<Value>>) {
    if let Some(value) = value {
        body[key] = value.into();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::LinkStatus;
    use crate::testing::{TOKEN, serve};

    fn ok(body: Value) -> (u16, String) {
        (200, body.to_string())
    }

    /// The JSON body of a request that the test server kept.
    fn sent(request: &str) -> Value {
        serde_json::from_str(request.split_once("\r\n\r\n").unwrap().1).unwrap()
    }

    #[tokio::test]
    async fn a_get_has_no_origin_and_a_post_has_every_header() {
        let server = serve(vec![ok(json!([])), ok(json!({}))]).await;
        let origin = server.gateway.url(&[]).unwrap();
        server.gateway.sessions().await.unwrap();
        server.gateway.ack("billing-api").await.unwrap();
        let requests = server.requests().await;
        for request in &requests {
            let request = request.to_lowercase();
            assert!(request.contains(&format!("authorization: bearer {TOKEN}\r\n")));
            assert!(request.contains("x-devbox-client: desktop/1.4.0\r\n"));
        }
        let (get, post) = (requests[0].to_lowercase(), requests[1].to_lowercase());
        assert!(get.starts_with("get /api/sessions http/1.1"));
        assert!(!get.contains("origin:"));
        assert!(post.starts_with("post /api/sessions/billing-api/status/ack "));
        let expected = origin.as_str().trim_end_matches('/');
        assert!(post.contains(&format!("origin: {expected}\r\n")), "{post}");
        assert!(post.contains("content-type: application/json\r\n"));
    }

    #[tokio::test]
    async fn a_redirect_never_takes_the_token_along() {
        let other = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let elsewhere = format!("http://{}/login", other.local_addr().unwrap());
        let server = serve(vec![(302, elsewhere.clone()), (307, elsewhere)]).await;
        assert_eq!(server.gateway.info().await, Err(Error::NotAGateway));
        assert_eq!(server.gateway.kill("a").await, Err(Error::NotAGateway));
        let waited = tokio::time::timeout(Duration::from_millis(100), other.accept()).await;
        assert!(waited.is_err(), "the other host was asked");
    }

    #[tokio::test]
    async fn a_web_page_is_not_a_gateway() {
        let page = || (200, "<html>Welcome</html>".to_owned());
        let server = serve(vec![page(), page(), ok(json!({"ok": "maybe"}))]).await;
        assert_eq!(server.gateway.info().await, Err(Error::NotAGateway));
        assert_eq!(server.gateway.kill("a").await, Err(Error::NotAGateway));
        assert_eq!(server.gateway.healthz().await, Err(Error::NotAGateway));
    }

    #[tokio::test]
    async fn a_failed_write_is_not_sent_again() {
        let server = serve(vec![(503, r#"{"error": "target offline"}"#.to_owned())]).await;
        let reason = "target offline".to_owned();
        let answer = server.gateway.input("a", "go on", None, None).await;
        assert_eq!(
            answer,
            Err(Error::Unavailable {
                reason,
                typed: None
            })
        );
        assert_eq!(server.requests().await.len(), 1);
    }

    #[test]
    fn an_answer_reads_back_as_it_was_written() {
        for body in [
            json!({"choice": "yes"}),
            json!({"choice": "no_note", "text": "Smaller steps"}),
            json!({"answers": {"Accent?": "Blue", "Sizes?": ["S", "M"], "Name?": {"text": "api"}}}),
            json!({"text": "go on"}),
        ] {
            let answer: PromptAnswer = serde_json::from_value(body.clone()).unwrap();
            assert_eq!(json!(answer), body);
        }
    }

    #[tokio::test]
    async fn answers_are_sent_as_the_gateway_reads_them() {
        let delivered = || ok(json!({"result": "delivered"}));
        let server = serve(vec![delivered(), delivered(), delivered()]).await;
        let note = PromptAnswer::Choice {
            choice: "no_note".to_owned(),
            text: Some("use a queue".to_owned()),
        };
        let questions = PromptAnswer::Answers {
            answers: BTreeMap::from([
                ("Which?".to_owned(), QuestionAnswer::Label("A".to_owned())),
                (
                    "Why?".to_owned(),
                    QuestionAnswer::Text {
                        text: "faster".to_owned(),
                    },
                ),
            ]),
        };
        let text = PromptAnswer::Text {
            text: "go on".to_owned(),
        };
        let gateway = &server.gateway;
        gateway.answer("a", "0-1", &note, Some("pm")).await.unwrap();
        gateway.answer("a", "0-2", &questions, None).await.unwrap();
        gateway.answer("a", "0-3", &text, None).await.unwrap();
        let requests = server.requests().await;
        assert!(requests[0].starts_with("POST /api/sessions/a/prompts/0-1/answer "));
        let bodies: Vec<Value> = requests.iter().map(|r| sent(r)).collect();
        assert_eq!(
            bodies,
            [
                json!({"choice": "no_note", "text": "use a queue", "via_pm": "pm"}),
                json!({"answers": {"Which?": "A", "Why?": {"text": "faster"}}}),
                json!({"text": "go on"}),
            ]
        );
    }

    #[tokio::test]
    async fn links_are_claimed_or_not() {
        let server = serve(vec![
            ok(json!({"claimed": true, "url": "https://example.com"})),
            ok(json!({"claimed": false})),
            ok(json!({"status": "opened"})),
        ])
        .await;
        let gateway = &server.gateway;
        let claimed = gateway.claim_link("a", "l1", "v").await.unwrap();
        assert_eq!(claimed.as_deref(), Some("https://example.com"));
        assert_eq!(gateway.claim_link("a", "l1", "v").await, Ok(None));
        let opened = gateway.ack_link("a", "l1", "v", LinkOutcome::Opened);
        assert_eq!(opened.await, Ok(()));
        let expected = json!({"id": "l1", "viewer": "v", "status": "opened"});
        assert_eq!(sent(&server.requests().await[2]), expected);
    }

    #[tokio::test]
    async fn the_links_of_a_session_say_which_can_be_claimed() {
        let server = serve(vec![ok(json!({
            "links": [
                {"id": "l1", "session": "a", "url": "https://example.com", "status": "pending", "can_claim": true},
                {"id": "l2", "session": "a", "url": "https://example.org", "status": "blocked", "can_claim": false},
            ],
            "browser": {"running": false, "available": true},
        }))])
        .await;
        let links = server.gateway.links("a", "v 1", true).await.unwrap();
        let first = &links[0];
        assert_eq!((first.id.as_str(), first.can_claim), ("l1", true));
        assert_eq!(first.status, LinkStatus::Pending);
        assert_eq!(links[1].status, LinkStatus::Blocked);
        let request = &server.requests().await[0];
        let path = "GET /api/sessions/a/links?viewer=v+1&active=1 ";
        assert!(request.starts_with(path), "{request}");
    }

    #[tokio::test]
    async fn the_browser_is_asked_started_and_stopped() {
        let status = |running: bool| ok(json!({"running": running, "available": true}));
        let server = serve(vec![status(false), status(true), status(false)]).await;
        let gateway = &server.gateway;
        assert!(!gateway.browser().await.unwrap().running);
        assert!(gateway.start_browser().await.unwrap().running);
        assert!(!gateway.stop_browser().await.unwrap().running);
        let requests = server.requests().await;
        for (request, method) in requests.iter().zip(["GET", "POST", "DELETE"]) {
            let start = format!("{method} /api/browser ");
            assert!(request.starts_with(&start), "{request}");
        }
    }

    #[tokio::test]
    async fn a_port_opens_in_the_gateways_browser() {
        let server = serve(vec![ok(json!({"status": "opened", "target": "remote"}))]).await;
        assert_eq!(server.gateway.open_port("a b", 5173).await, Ok(()));
        let request = &server.requests().await[0];
        let start = "POST /api/sessions/a%20b/ports/5173/open ";
        assert!(request.starts_with(start), "{request}");
    }

    #[test]
    fn each_attention_action_has_its_body() {
        let snooze = |s| AttentionAction::Snooze(s).body();
        assert_eq!(
            snooze(Snooze::For("1h".to_owned())),
            json!({"action": "snooze", "for": "1h"})
        );
        assert_eq!(
            snooze(Snooze::Until(1_767_618_000.0)),
            json!({"action": "snooze", "for": 1_767_618_000.0})
        );
        assert_eq!(
            snooze(Snooze::NextEvent),
            json!({"action": "snooze", "next_event": true})
        );
        assert_eq!(
            AttentionAction::Workflow(Some(Workflow::Spike)).body(),
            json!({"action": "workflow", "workflow": "spike"})
        );
        assert_eq!(
            AttentionAction::Workflow(None).body(),
            json!({"action": "workflow", "workflow": "auto"})
        );
    }
}
