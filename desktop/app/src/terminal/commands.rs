//! What the page may ask about terminals. One channel for each pane carries both its states, as JSON, and
//! its output, as bytes, so that they keep their order.

use tauri::State;
use tauri::ipc::{Channel, InvokeResponseBody};

use super::pane::Command;
use super::{Session, Shown, Size, Terminals};
use crate::gateways::{Gateways, Problem};

/// Opens a session's terminal and gives the number of its pane, for the other commands. The channel gets its
/// states and its output until `terminal_close`.
#[tauri::command]
pub async fn terminal_open(
    terminals: State<'_, Terminals>,
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    columns: u16,
    rows: u16,
    channel: Channel<InvokeResponseBody>,
) -> Result<u32, Problem> {
    let size = Size::new(columns, rows)?;
    let show = move |shown| {
        // The page is gone, and `Terminals::close_all` follows.
        let _ = channel.send(body(shown));
    };
    let session = Session { gateway, uid };
    Ok(terminals.open(gateways.inner().clone(), session, size, show))
}

/// The page sends one call at a time, because calls that overlap could swap what was typed.
#[tauri::command]
pub async fn terminal_input(
    terminals: State<'_, Terminals>,
    pane: u32,
    text: String,
) -> Result<(), Problem> {
    terminals.send(pane, Command::Input(text));
    Ok(())
}

#[tauri::command]
pub async fn terminal_resize(
    terminals: State<'_, Terminals>,
    pane: u32,
    columns: u16,
    rows: u16,
) -> Result<(), Problem> {
    terminals.send(pane, Command::Resize(Size::new(columns, rows)?));
    Ok(())
}

/// Holds the output of a connection back, or lets it come again.
#[tauri::command]
pub async fn terminal_pause(
    terminals: State<'_, Terminals>,
    pane: u32,
    connection: u32,
    paused: bool,
) -> Result<(), Problem> {
    terminals.send(pane, Command::Pause { connection, paused });
    Ok(())
}

/// Says whether the user can see a pane now: it is on screen, and the window is visible.
#[tauri::command]
pub async fn terminal_show(
    terminals: State<'_, Terminals>,
    pane: u32,
    shown: bool,
) -> Result<(), Problem> {
    terminals.show(pane, shown);
    Ok(())
}

/// Connects a session that is not connected. Its terminals follow by themselves once the list says so.
#[tauri::command]
pub async fn terminal_reconnect(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
) -> Result<(), Problem> {
    super::reconnect(&gateways, &Session { gateway, uid }).await
}

/// Takes or renews the typing lease of a session. `holder` is an id that the page picks once.
#[tauri::command]
pub async fn typing_take(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    holder: String,
) -> Result<(), Problem> {
    super::take_typing(&gateways, &Session { gateway, uid }, &holder).await
}

#[tauri::command]
pub async fn typing_release(
    gateways: State<'_, Gateways>,
    gateway: String,
    uid: String,
    holder: String,
) -> Result<(), Problem> {
    super::release_typing(&gateways, &Session { gateway, uid }, &holder).await
}

/// Closes a pane. The session goes on.
#[tauri::command]
pub async fn terminal_close(terminals: State<'_, Terminals>, pane: u32) -> Result<(), Problem> {
    terminals.close(pane);
    Ok(())
}

fn body(shown: Shown) -> InvokeResponseBody {
    match shown {
        Shown::Output(bytes) => InvokeResponseBody::Raw(bytes),
        Shown::State(state) => {
            let json = serde_json::to_string(&state).expect("a state is plain JSON");
            InvokeResponseBody::Json(json)
        }
    }
}
