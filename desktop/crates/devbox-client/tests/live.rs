//! The crate against a real gateway. Needs `ttyd`, `zellij` and Python with `requirements.txt`; a missing
//! one fails the tests and is named.

mod support;

use std::time::Duration;

use devbox_client::model::Connection;
use devbox_client::{Error, Event, Events, Node, PromptAnswer, Session, State, StreamStatus};
use serde_json::{Value, json};
use support::TestGateway;

/// Reads events into `state` until it holds what the test waits for.
async fn follow(events: &mut Events, state: &mut State, what: &str, done: impl Fn(&State) -> bool) {
    let read = async {
        while !done(state) {
            state.apply(&events.next().await.expect("the stream ended"));
        }
    };
    let read = tokio::time::timeout(Duration::from_secs(30), read).await;
    read.unwrap_or_else(|_| panic!("never saw {what}"));
}

/// The fields of `sent` that a model did not keep as they were. Null counts as missing.
fn lost(path: &str, sent: &Value, kept: &Value) -> Vec<String> {
    match (sent, kept) {
        (Value::Null, _) => Vec::new(),
        (Value::Object(sent), Value::Object(_)) => {
            let fields = sent.iter();
            fields
                .flat_map(|(k, v)| lost(&format!("{path}.{k}"), v, &kept[k]))
                .collect()
        }
        (Value::Array(sent), Value::Array(list)) if sent.len() == list.len() => {
            let items = sent.iter().zip(list);
            items
                .flat_map(|(s, k)| lost(&format!("{path}[]"), s, k))
                .collect()
        }
        _ if sent == kept || sent.is_number() && sent.as_f64() == kept.as_f64() => Vec::new(),
        _ => vec![format!("{path}: sent {sent}, kept {kept}")],
    }
}

#[tokio::test]
async fn info_lists_the_features() {
    let gateway = TestGateway::start().await;
    let info = gateway.client().info().await.unwrap();
    assert!(info.has("terminal-uid"), "{info:?}");
    assert_eq!(info.auth_mode, "token");
}

#[tokio::test]
async fn a_wrong_token_is_unauthorized() {
    let gateway = TestGateway::start().await;
    let client = gateway.client_with("wrong");
    assert_eq!(client.info().await, Err(Error::Unauthorized));
    assert_eq!(client.kill("any").await, Err(Error::Unauthorized));
}

#[tokio::test]
async fn a_session_is_created_listed_and_killed() {
    let gateway = TestGateway::start().await;
    let client = gateway.client();
    let created = gateway.create("billing").await;
    assert_eq!(created.connection, Connection::Connected);
    assert!(!created.uid.is_empty());

    let listed = client.sessions().await.unwrap();
    let uids: Vec<&str> = listed.iter().map(|s| s.uid.as_str()).collect();
    assert_eq!(uids, [&created.uid]);

    client.kill("billing").await.unwrap();
    let gone = client.session("billing").await;
    assert_eq!(gone, Err(Error::NotFound { successor: None }));
}

#[tokio::test]
async fn an_answer_to_an_unknown_prompt_is_stale() {
    let gateway = TestGateway::start().await;
    gateway.create("billing").await;
    let answer = PromptAnswer::Choice {
        choice: "yes".to_owned(),
        text: None,
    };
    let client = gateway.client();
    let answered = client.answer("billing", "0-999", &answer, None);
    let Err(Error::Stale { body }) = answered.await else {
        panic!("not stale");
    };
    assert_eq!(body["error"], "stale");
}

#[tokio::test]
async fn environments_and_the_typing_lease_answer() {
    let gateway = TestGateway::start().await;
    gateway.create("billing").await;
    let client = gateway.client();
    let environments = client.environments().await.unwrap();
    assert!(environments.iter().any(|e| e.env_type == "local"));
    let lease = client.typing("billing", "window-1").await.unwrap();
    assert_eq!(lease.holder, "window-1");
    assert!(client.release_typing("billing", "window-1").await.unwrap());
}

#[tokio::test]
async fn the_models_keep_every_field_as_it_was_sent() {
    let gateway = TestGateway::start().await;
    gateway.create("billing").await;
    let sent = gateway.raw("/api/sessions/billing").await;
    let kept: Session = serde_json::from_value(sent.clone()).unwrap();
    assert_eq!(lost("session", &sent, &json!(kept)), [""; 0]);

    let mut sent = Value::Null;
    while sent.is_null() {
        // The gateway works the nodes out every second.
        tokio::time::sleep(Duration::from_millis(100)).await;
        sent = gateway.raw("/api/sessions/billing/tree").await["nodes"]["billing"].take();
    }
    let kept: Node = serde_json::from_value(sent.clone()).unwrap();
    assert_eq!(kept.name, "billing");
    assert_eq!(lost("node", &sent, &json!(kept)), [""; 0]);
}

#[tokio::test]
async fn sessions_come_and_go_in_the_stream() {
    let gateway = TestGateway::start().await;
    let (mut events, mut state) = (gateway.client().events(), State::new());
    let first = gateway.create("billing").await;
    follow(&mut events, &mut state, "the new session", |s| {
        s.get(&first.uid).is_some()
    })
    .await;

    gateway.client().kill("billing").await.unwrap();
    follow(&mut events, &mut state, "its end", |s| {
        s.by_name("billing").is_none()
    })
    .await;

    let second = gateway.create("billing").await;
    assert_ne!(first.uid, second.uid);
    follow(&mut events, &mut state, "the second one", |s| {
        s.get(&second.uid).is_some()
    })
    .await;
    assert_eq!(state.get(&first.uid), None);
    assert_eq!(state.nodes().count(), 1);
}

#[tokio::test]
async fn the_stream_survives_a_restart_of_the_gateway() {
    let mut gateway = TestGateway::start().await;
    let created = gateway.create("billing").await;
    let (mut events, mut state) = (gateway.client().events(), State::new());
    follow(&mut events, &mut state, "the session", |s| {
        s.get(&created.uid).is_some()
    })
    .await;

    gateway.stop();
    gateway.start_again().await;
    let mut seen = Vec::new();
    while !matches!(seen.last(), Some(Event::Snapshot { .. })) {
        let event = tokio::time::timeout(Duration::from_secs(60), events.next()).await;
        seen.push(event.expect("no new snapshot").unwrap());
    }
    let lost = |e: &Event| matches!(e, Event::Connection(StreamStatus::Reconnecting { .. }));
    assert!(seen.iter().any(lost), "{seen:?}");
    state.apply(seen.last().unwrap());
    // A gateway that just started may not have worked out its sessions: then they follow as a patch.
    follow(&mut events, &mut state, "the session again", |s| {
        s.get(&created.uid).is_some()
    })
    .await;
    gateway.wait_until_restored("billing").await;
}

#[tokio::test]
async fn a_wrong_token_ends_the_stream() {
    let gateway = TestGateway::start().await;
    let mut events = gateway.client_with("wrong").events();
    let connecting = Event::Connection(StreamStatus::Connecting);
    let unauthorized = Event::Connection(StreamStatus::Unauthorized);
    assert_eq!(events.next().await, Some(connecting));
    assert_eq!(events.next().await, Some(unauthorized));
    assert_eq!(events.next().await, None);
}
