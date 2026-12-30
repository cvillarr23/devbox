//! The gateways' own Chrome, in the page's Browser panes. This is Tauri managed state: each pane has a
//! connection to one gateway's screen, by a number. The page draws the screen, and this only carries the
//! bytes, so that the page needs neither the gateway's address nor its token.

pub mod commands;
#[cfg(test)]
mod tests;

use std::collections::HashMap;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU32, Ordering};

use devbox_client::{Error, Gateway, Screen};
use serde::Serialize;
use tokio::sync::mpsc::{UnboundedReceiver, UnboundedSender, unbounded_channel};

use crate::gateways::{Gateways, Problem};

/// What a pane is told, in this order: bytes come only after [`State::Open`].
#[derive(Clone, Debug, PartialEq)]
pub enum Shown {
    State(State),
    Bytes(Vec<u8>),
}

/// How a pane's connection is. Every state but `Open` is its last: the page opens another one when the user
/// asks.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum State {
    Open,
    /// The browser isn't running. It is started only when the user asks.
    Stopped,
    /// The gateway has no browser to run.
    Unavailable,
    Lost {
        problem: Problem,
    },
}

#[derive(Default)]
pub struct Screens {
    last: AtomicU32,
    /// Dropping a sender ends that pane's task, which closes the connection and leaves the browser running.
    panes: Mutex<HashMap<u32, UnboundedSender<Vec<u8>>>>,
}

impl Screens {
    /// Connects to the gateway's screen in the background, so it must be called in a tokio runtime. Gives the
    /// pane's number.
    fn open(
        &self,
        gateways: Gateways,
        gateway: String,
        show: impl Fn(Shown) + Send + Sync + 'static,
    ) -> u32 {
        let (sender, to_send) = unbounded_channel();
        let id = self.last.fetch_add(1, Ordering::Relaxed) + 1;
        self.panes.lock().unwrap().insert(id, sender);
        tokio::spawn(run(gateways, gateway, to_send, show));
        id
    }

    /// A pane that is gone has nobody left to tell, so late bytes for it are dropped.
    fn send(&self, id: u32, bytes: Vec<u8>) {
        if let Some(pane) = self.panes.lock().unwrap().get(&id) {
            let _ = pane.send(bytes);
        }
    }

    fn close(&self, id: u32) {
        self.panes.lock().unwrap().remove(&id);
    }

    /// For a page that loads again: it doesn't know the panes of the one before.
    pub fn close_all(&self) {
        self.panes.lock().unwrap().clear();
    }
}

/// One pane's connection, until it ends or the pane closes.
async fn run(
    gateways: Gateways,
    gateway: String,
    mut to_send: UnboundedReceiver<Vec<u8>>,
    show: impl Fn(Shown),
) {
    let end = tokio::select! {
        end = connect_and_relay(&gateways, &gateway, &mut to_send, &show) => end,
        () = removed(&gateways, &gateway) => Some(lost(Problem::Removed)),
    };
    if let Some(end) = end {
        show(Shown::State(end));
    }
}

fn lost(problem: impl Into<Problem>) -> State {
    let problem = problem.into();
    State::Lost { problem }
}

/// `None` when the pane was closed.
async fn connect_and_relay(
    gateways: &Gateways,
    gateway: &str,
    to_send: &mut UnboundedReceiver<Vec<u8>>,
    show: &impl Fn(Shown),
) -> Option<State> {
    let connected = tokio::select! {
        connected = connect(gateways, gateway) => connected,
        // Nothing is sent before the screen is open, so this is the pane being closed.
        _ = to_send.recv() => return None,
    };
    match connected {
        Ok(screen) => {
            show(Shown::State(State::Open));
            relay(screen, to_send, show).await
        }
        Err(state) => Some(state),
    }
}

async fn connect(gateways: &Gateways, gateway: &str) -> Result<Screen, State> {
    let client = signed_in(gateways, gateway).await.map_err(lost)?;
    let browser = client.browser().await.map_err(not_opened)?;
    if !browser.available {
        return Err(State::Unavailable);
    }
    if !browser.running {
        return Err(State::Stopped);
    }
    client.screen().await.map_err(not_opened)
}

/// The gateway's client. When the app starts, that waits for the keychain, and for the user it may ask.
async fn signed_in(gateways: &Gateways, gateway: &str) -> Result<Gateway, Problem> {
    let mut changes = gateways.changes();
    loop {
        if let Some(client) = gateways.client(gateway) {
            return Ok(client);
        }
        let status = gateways.status(gateway).ok_or(Problem::Removed)?;
        if status.is_stale() {
            return Err(Problem::Unauthorized);
        }
        if changes.changed().await.is_err() {
            return Err(Problem::Removed);
        }
    }
}

/// Until the gateway is removed. Its token is gone from the app then, so its screen must be too.
async fn removed(gateways: &Gateways, gateway: &str) {
    let mut changes = gateways.changes();
    while gateways.status(gateway).is_some() && changes.changed().await.is_ok() {}
}

fn not_opened(error: Error) -> State {
    match error {
        // The browser stopped after the gateway said that it runs.
        Error::Unavailable { .. } => State::Stopped,
        // Older gateways, and those without a browser to run.
        Error::MissingFeature { .. } | Error::NotFound { .. } => State::Unavailable,
        error => lost(error),
    }
}

async fn relay(
    mut screen: Screen,
    to_send: &mut UnboundedReceiver<Vec<u8>>,
    show: &impl Fn(Shown),
) -> Option<State> {
    let sender = screen.sender();
    loop {
        tokio::select! {
            received = screen.next() => match received? {
                Ok(bytes) => show(Shown::Bytes(bytes.into())),
                Err(error) => return Some(lost(error)),
            },
            // A screen that has ended says so itself, in the other branch.
            bytes = to_send.recv() => drop(sender.send(bytes?)),
        }
    }
}
