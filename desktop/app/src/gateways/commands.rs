//! What the page may ask. A token comes in once, and never goes back out.

use devbox_client::model::Message;
use devbox_client::{NewMessage, PromptAnswer, Session};
use serde_json::Value;
use tauri::State;
use tauri::ipc::Channel;

use super::actions::{Answered, AttentionRequest};
use super::file::AuthKind;
use super::problem::Problem;
use super::start::{Created, Spawned, StartRequest};
use super::{Found, GatewaySessions, Gateways, NewGateway, Overview};

/// Sends every gateway now, and again after each change. A page that loads again replaces the one before.
#[tauri::command]
pub async fn gateways_watch(
    gateways: State<'_, Gateways>,
    channel: Channel<Overview>,
) -> Result<(), Problem> {
    gateways.watch(move |overview| channel.send(overview).is_ok());
    Ok(())
}

/// Sends the sessions of every gateway now, and again after each change.
#[tauri::command]
pub async fn sessions_watch(
    gateways: State<'_, Gateways>,
    channel: Channel<Vec<GatewaySessions>>,
) -> Result<(), Problem> {
    gateways.watch_sessions(move |sessions| channel.send(sessions).is_ok());
    Ok(())
}

/// Marks a session as seen, when the user opens it.
#[tauri::command]
pub async fn session_ack(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
) -> Result<(), Problem> {
    gateways.ack(&gateway, &uid).await
}

#[tauri::command]
pub async fn session_reconnect(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
) -> Result<(), Problem> {
    gateways.reconnect_session(&gateway, &uid).await
}

/// Ends the session and everything that runs in it.
#[tauri::command]
pub async fn session_end(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
) -> Result<(), Problem> {
    gateways.end_session(&gateway, &uid).await
}

#[tauri::command]
pub async fn session_attention(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    request: AttentionRequest,
) -> Result<(), Problem> {
    gateways.set_attention(&gateway, &uid, request).await
}

#[tauri::command]
pub async fn prompt_answer(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    prompt_id: String,
    answer: PromptAnswer,
) -> Result<Answered, Problem> {
    gateways
        .answer_prompt(&gateway, &uid, &prompt_id, answer)
        .await
}

#[tauri::command]
pub async fn agent_input(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    text: String,
) -> Result<Answered, Problem> {
    gateways.type_into_agent(&gateway, &uid, &text).await
}

#[tauri::command]
pub async fn messages_read(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    child: Option<String>,
) -> Result<Vec<Message>, Problem> {
    gateways.messages_of(&gateway, &uid, child.as_deref()).await
}

#[tauri::command]
pub async fn message_send(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    child: Option<String>,
    message: NewMessage,
) -> Result<(), Problem> {
    gateways
        .send_message(&gateway, &uid, child.as_deref(), message)
        .await
}

#[tauri::command]
pub async fn session_needs(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
) -> Result<Value, Problem> {
    gateways.needs_of(&gateway, &uid).await
}

#[tauri::command]
pub async fn session_list(
    gateways: State<'_, Gateways>,
    gateway: String,
) -> Result<Vec<Session>, Problem> {
    gateways.session_list(&gateway).await
}

/// Creates a session without an agent.
#[tauri::command]
pub async fn session_create(
    gateways: State<'_, Gateways>,
    gateway: String,
    request: StartRequest,
) -> Result<Created, Problem> {
    gateways.session_create(&gateway, request).await
}

/// Starts a session with an agent, under PARENT when it is set.
#[tauri::command]
pub async fn session_spawn(
    gateways: State<'_, Gateways>,
    gateway: String,
    parent: Option<String>,
    request: StartRequest,
) -> Result<Spawned, Problem> {
    gateways
        .session_spawn(&gateway, parent.as_deref(), request)
        .await
}

#[tauri::command]
pub async fn gateway_environments(
    gateways: State<'_, Gateways>,
    gateway: String,
) -> Result<Value, Problem> {
    gateways.gateway_environments(&gateway).await
}

#[tauri::command]
pub async fn gateway_providers(
    gateways: State<'_, Gateways>,
    gateway: String,
) -> Result<Value, Problem> {
    gateways.gateway_providers(&gateway).await
}

#[tauri::command]
pub async fn provider_models(
    gateways: State<'_, Gateways>,
    gateway: String,
    provider: String,
    agent: String,
    environment: String,
) -> Result<Value, Problem> {
    gateways
        .provider_models(&gateway, &provider, &agent, &environment)
        .await
}

#[tauri::command]
pub async fn provider_spend(
    gateways: State<'_, Gateways>,
    gateway: String,
    provider: String,
    environment: String,
) -> Result<Value, Problem> {
    gateways
        .provider_spend(&gateway, &provider, &environment)
        .await
}

/// What is at an address, before anything is added.
#[tauri::command]
pub async fn gateway_probe(address: String) -> Result<Found, Problem> {
    super::probe(&address).await
}

/// Checks a new gateway and adds it. Gives its id.
#[tauri::command]
pub async fn gateway_add(
    gateways: State<'_, Gateways>,
    address: String,
    label: String,
    auth: AuthKind,
    token: Option<String>,
) -> Result<String, Problem> {
    let new = NewGateway {
        address,
        label,
        auth,
        token: token.unwrap_or_default(),
    };
    gateways.add(new).await
}

#[tauri::command]
pub async fn gateway_sign_in(
    gateways: State<'_, Gateways>,
    id: String,
    token: String,
) -> Result<(), Problem> {
    gateways.sign_in(&id, &token).await
}

#[tauri::command]
pub async fn gateway_remove(gateways: State<'_, Gateways>, id: String) -> Result<(), Problem> {
    gateways.remove(&id).await
}
