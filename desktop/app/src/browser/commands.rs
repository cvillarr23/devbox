//! What the page may ask about a gateway's browser. One channel for each pane carries both its states, as JSON,
//! and the screen's bytes, so that they keep their order.

use tauri::State;
use tauri::ipc::{Channel, InvokeBody, InvokeResponseBody, Request};

use super::{Screens, Shown};
use crate::gateways::{Gateways, Problem};

/// Names the pane of a `browser_send`, whose body is only bytes.
const PANE_HEADER: &str = "pane";

/// Opens the screen of a gateway's browser and gives the number of its pane, for the other commands. The channel
/// gets its states and its bytes until `browser_close`.
#[tauri::command]
pub async fn browser_open(
    screens: State<'_, Screens>,
    gateways: State<'_, Gateways>,
    gateway: String,
    channel: Channel<InvokeResponseBody>,
) -> Result<u32, Problem> {
    let show = move |shown| {
        // The page is gone, and `Screens::close_all` follows.
        let _ = channel.send(body(shown));
    };
    Ok(screens.open(gateways.inner().clone(), gateway, show))
}

/// Sends the raw body to the screen. The page sends one call at a time, because calls that overlap could swap
/// their bytes.
#[tauri::command]
pub async fn browser_send(
    screens: State<'_, Screens>,
    request: Request<'_>,
) -> Result<(), Problem> {
    let (pane, bytes) = read(&request).ok_or_else(|| Problem::Invalid {
        reason: "the bytes or the number of the pane are missing".to_owned(),
    })?;
    screens.send(pane, bytes);
    Ok(())
}

/// Closes a pane's connection. The browser goes on.
#[tauri::command]
pub async fn browser_close(screens: State<'_, Screens>, pane: u32) -> Result<(), Problem> {
    screens.close(pane);
    Ok(())
}

#[tauri::command]
pub async fn browser_start(gateways: State<'_, Gateways>, gateway: String) -> Result<(), Problem> {
    gateways.start_browser(&gateway).await
}

#[tauri::command]
pub async fn browser_stop(gateways: State<'_, Gateways>, gateway: String) -> Result<(), Problem> {
    gateways.stop_browser(&gateway).await
}

/// Shows a port that a session listens on in the browser of its gateway.
#[tauri::command]
pub async fn port_open(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    port: u16,
) -> Result<(), Problem> {
    gateways.open_port(&gateway, &uid, port).await
}

fn read(request: &Request<'_>) -> Option<(u32, Vec<u8>)> {
    let pane = request.headers().get(PANE_HEADER)?.to_str().ok()?;
    let InvokeBody::Raw(bytes) = request.body() else {
        return None;
    };
    Some((pane.parse().ok()?, bytes.clone()))
}

fn body(shown: Shown) -> InvokeResponseBody {
    match shown {
        Shown::Bytes(bytes) => InvokeResponseBody::Raw(bytes),
        Shown::State(state) => {
            let json = serde_json::to_string(&state).expect("a state is plain JSON");
            InvokeResponseBody::Json(json)
        }
    }
}
