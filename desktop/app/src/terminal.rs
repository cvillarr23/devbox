//! The open terminals. This is Tauri managed state: each pane of the page has one, by a number, and its own
//! task keeps it connected.

pub mod commands;
mod pane;
mod step;
#[cfg(test)]
mod tests;
mod views;

use std::collections::HashMap;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU32, Ordering};

use devbox_client::Gateway;
use tokio::sync::mpsc::{UnboundedSender, unbounded_channel};

use crate::gateways::{Gateways, Problem};
use pane::{Command, Pane};
pub use step::State;
use views::Views;

/// What a pane is told, in this order: output always belongs to the last [`State::Open`].
#[derive(Clone, Debug, PartialEq)]
pub enum Shown {
    State(State),
    Output(Vec<u8>),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Size {
    pub columns: u16,
    pub rows: u16,
}

impl Size {
    /// A pane that isn't laid out measures 0, and Zellij would shrink the session for everybody.
    fn new(columns: u16, rows: u16) -> Result<Self, Problem> {
        if columns == 0 || rows == 0 {
            let reason = "a terminal needs at least one column and row".to_owned();
            return Err(Problem::Invalid { reason });
        }
        Ok(Self { columns, rows })
    }
}

#[derive(Default)]
pub struct Terminals {
    last: AtomicU32,
    /// Dropping a sender ends that pane's task, which closes the connection and leaves the session running.
    panes: Mutex<HashMap<u32, UnboundedSender<Command>>>,
    views: Views,
}

impl Terminals {
    /// Opens a session's terminal and keeps it connected in the background, so it must be called in a tokio
    /// runtime. Gives the pane's number. The pane that was shown least recently is closed when there are too
    /// many.
    fn open(
        &self,
        gateways: Gateways,
        session: Session,
        size: Size,
        show: impl Fn(Shown) + Send + 'static,
    ) -> u32 {
        let (sender, commands) = unbounded_channel();
        let id = self.last.fetch_add(1, Ordering::Relaxed) + 1;
        self.panes.lock().unwrap().insert(id, sender);
        if let Some(left_out) = self.views.add(id, session.clone()) {
            self.send(left_out, Command::LeaveOut);
            self.close(left_out);
        }
        let views = self.views.clone();
        let pane = Pane::new(id, gateways, views, session, size, commands, show);
        tokio::spawn(pane.run());
        id
    }

    /// A pane that is gone has nobody left to tell, so a late command for it is dropped.
    fn send(&self, id: u32, command: Command) {
        if let Some(pane) = self.panes.lock().unwrap().get(&id) {
            let _ = pane.send(command);
        }
    }

    /// Whether the user can see the pane now. One that was just opened counts as shown.
    fn show(&self, id: u32, shown: bool) {
        self.views.show(id, shown);
    }

    #[cfg(target_os = "macos")]
    pub fn is_window_closed(&self) -> bool {
        self.views.is_window_closed()
    }

    pub fn set_window_closed(&self, closed: bool) {
        self.views.set_window_closed(closed);
    }

    fn close(&self, id: u32) {
        self.panes.lock().unwrap().remove(&id);
        self.views.remove(id);
    }

    /// For a page that loads again: it doesn't know the panes of the one before.
    pub fn close_all(&self) {
        self.panes.lock().unwrap().clear();
        self.views.clear();
    }
}

/// A session for good: its name can pass to another session, its uid can't.
#[derive(Clone, Debug)]
pub struct Session {
    pub gateway: String,
    pub uid: String,
}

/// For the requests that know a session by its name: the name it has now, and its gateway. A session that
/// ended has none, and its pane says so itself.
fn by_name(gateways: &Gateways, session: &Session) -> Option<(Gateway, String)> {
    let name = gateways.with_state(&session.gateway, |state| {
        state.get(&session.uid).map(|node| node.name.clone())
    });
    Some((gateways.client(&session.gateway)?, name??))
}

async fn reconnect(gateways: &Gateways, session: &Session) -> Result<(), Problem> {
    if let Some((client, name)) = by_name(gateways, session) {
        client.reconnect(&name, false).await?;
    }
    Ok(())
}

/// Keeps devbox from typing into the session while the user does.
async fn take_typing(gateways: &Gateways, session: &Session, holder: &str) -> Result<(), Problem> {
    if let Some((client, name)) = by_name(gateways, session) {
        client.typing(&name, holder).await?;
    }
    Ok(())
}

async fn release_typing(
    gateways: &Gateways,
    session: &Session,
    holder: &str,
) -> Result<(), Problem> {
    if let Some((client, name)) = by_name(gateways, session) {
        client.release_typing(&name, holder).await?;
    }
    Ok(())
}
