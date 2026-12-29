//! The crate against a real gateway. Needs `ttyd`, `zellij` and Python with `requirements.txt`; a missing
//! one fails the tests and is named.

mod support;

use devbox_client::model::Connection;
use devbox_client::{Error, PromptAnswer};
use support::TestGateway;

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
