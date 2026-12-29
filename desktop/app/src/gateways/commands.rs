//! What the page may ask. A token comes in once, and never goes back out.

use tauri::State;
use tauri::ipc::Channel;

use super::file::AuthKind;
use super::problem::Problem;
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
