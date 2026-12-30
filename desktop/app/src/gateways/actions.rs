//! What the sidebar does to a session. The page names it by gateway id and uid; the gateway knows it by name,
//! so each request goes to the name the uid has now, never to another session that took an old one.

use devbox_client::{AttentionAction, Error, Gateway, PromptAnswer, Session, Snooze};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use super::Gateways;
use super::problem::Problem;

/// The body of an attention request, as the dashboard's components make it.
#[derive(Debug, Deserialize)]
pub struct AttentionRequest {
    action: Verb,
    #[serde(rename = "for")]
    time: Option<Time>,
    #[serde(default)]
    next_event: bool,
    /// The `rev` of the attention the user saw.
    base_rev: Option<u64>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Verb {
    Dismiss,
    Snooze,
    Seen,
    Unseen,
}

/// How long to snooze: `1h` and the like, or a time in epoch seconds.
#[derive(Debug, Deserialize)]
#[serde(untagged)]
enum Time {
    Span(String),
    Until(f64),
}

impl AttentionRequest {
    fn action(self) -> Result<AttentionAction, Problem> {
        Ok(match self.action {
            Verb::Dismiss => AttentionAction::Dismiss,
            Verb::Snooze => AttentionAction::Snooze(snooze(self.time, self.next_event)?),
            Verb::Seen => AttentionAction::Seen,
            Verb::Unseen => AttentionAction::Unseen,
        })
    }
}

fn snooze(time: Option<Time>, next_event: bool) -> Result<Snooze, Problem> {
    match time {
        Some(Time::Span(span)) => Ok(Snooze::For(span)),
        Some(Time::Until(time)) => Ok(Snooze::Until(time)),
        None if next_event => Ok(Snooze::NextEvent),
        None => Err(Problem::Invalid {
            reason: "a snooze needs a time".to_owned(),
        }),
    }
}

/// What the gateway said to an answer, as an HTTP status and body. The page words these with the code it
/// shares with the dashboard.
#[derive(Debug, PartialEq, Serialize)]
pub struct Answered {
    status: u16,
    data: Value,
}

impl Answered {
    /// Every failure that is about the answer itself. The others are a [`Problem`] like any call's.
    fn from_error(error: Error) -> Result<Self, Problem> {
        let (status, data) = match error {
            Error::Stale { body } => (409, body),
            Error::Busy { reason } => (423, json!({"reason": reason})),
            Error::HelperTooOld { reason } => (501, json!({"error": reason})),
            Error::Unavailable { reason, typed } => (503, unavailable(reason, typed)),
            other => return Err(other.into()),
        };
        Ok(Self { status, data })
    }
}

/// Leaves `typed` out when the gateway didn't say, because an empty list means that nothing was typed.
fn unavailable(reason: String, typed: Option<Vec<String>>) -> Value {
    let mut data = json!({"error": reason});
    if let Some(typed) = typed {
        data["typed"] = json!(typed);
    }
    data
}

impl Gateways {
    pub(super) fn connected(&self, id: &str) -> Result<Gateway, Problem> {
        self.client(id).ok_or_else(|| Problem::Network {
            reason: "not connected".to_owned(),
        })
    }

    pub(super) fn named(&self, id: &str, uid: &str) -> Result<(Gateway, String), Problem> {
        let name = self.with_state(id, |state| state.get(uid).map(|node| node.name.clone()));
        let name = name.ok_or(Problem::Removed)?.ok_or(Problem::Ended)?;
        Ok((self.connected(id)?, name))
    }

    /// Connects the session again, also one that is connected.
    pub async fn reconnect_session(&self, id: &str, uid: &str) -> Result<(), Problem> {
        let (client, name) = self.named(id, uid)?;
        client.reconnect(&name, true).await?;
        Ok(())
    }

    pub async fn end_session(&self, id: &str, uid: &str) -> Result<(), Problem> {
        let (client, name) = self.named(id, uid)?;
        Ok(client.kill(&name).await?)
    }

    pub async fn set_attention(
        &self,
        id: &str,
        uid: &str,
        request: AttentionRequest,
    ) -> Result<(), Problem> {
        let (client, name) = self.named(id, uid)?;
        let base_rev = request.base_rev;
        client
            .attention(&name, &request.action()?, base_rev)
            .await?;
        Ok(())
    }

    pub async fn answer_prompt(
        &self,
        id: &str,
        uid: &str,
        prompt_id: &str,
        answer: PromptAnswer,
    ) -> Result<Answered, Problem> {
        let (client, name) = self.named(id, uid)?;
        match client.answer(&name, prompt_id, &answer, None).await {
            Ok(()) => Ok(Answered {
                status: 200,
                data: json!({}),
            }),
            Err(error) => Answered::from_error(error),
        }
    }

    /// The session's Needs-me widget, for the dialog that ends it.
    pub async fn needs_of(&self, id: &str, uid: &str) -> Result<Value, Problem> {
        let (client, name) = self.named(id, uid)?;
        Ok(client.widget(&name, "needs").await?)
    }

    /// The gateway's session list, which holds each session's PRs.
    pub async fn session_list(&self, id: &str) -> Result<Vec<Session>, Problem> {
        Ok(self.connected(id)?.sessions().await?)
    }
}
