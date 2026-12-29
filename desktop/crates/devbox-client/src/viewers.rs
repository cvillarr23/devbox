//! `GET /api/viewers`: which terminals this window and the others show.

use std::collections::BTreeMap;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::json;
use tokio::sync::mpsc::{UnboundedReceiver, UnboundedSender, unbounded_channel};
use tokio::sync::watch;
use tokio::time::{Instant, sleep};
use tokio_tungstenite::tungstenite::Message;

use crate::backoff::{Backoff, random_bits};
use crate::error::Error;
use crate::gateway::Gateway;
use crate::model::ViewerStates;
use crate::socket::{self, Socket};

/// The most sessions that one window may report.
const MAX_TERMINALS: usize = 16;

/// What [`Viewers::next`] gives.
#[derive(Clone, Debug, PartialEq)]
#[non_exhaustive]
pub enum ViewersEvent {
    /// What the other viewers show, and which terminals of this one the gateway closed.
    States(ViewerStates),
    /// The connection failed or ended with `error`. The next attempt follows after 1 to 30 seconds, and
    /// sends the last report again.
    Reconnecting { attempt: u32, error: Error },
    /// The credential is wrong, the last event.
    Unauthorized,
}

/// One window, as the gateway knows it. Dropping it closes the connection.
#[derive(Debug)]
pub struct Viewers {
    id: String,
    report: watch::Sender<Option<String>>,
    events: UnboundedReceiver<ViewersEvent>,
}

impl Viewers {
    /// The id for [`Gateway::terminal`]. It stays the same when the connection is lost and comes back.
    pub fn id(&self) -> &str {
        &self.id
    }

    /// Tells the gateway every session whose terminal this window has or wants open, by **name**, at most
    /// 16, and whether the user can see it now. It replaces the report before. Report a terminal as shown
    /// before opening it.
    pub fn report(&self, terminals: &[(&str, bool)]) -> Result<(), Error> {
        if terminals.len() > MAX_TERMINALS {
            return Err(Error::invalid("a window can report at most 16 terminals"));
        }
        let terminals: BTreeMap<_, _> = terminals.iter().copied().collect();
        let report = json!({"terminals": terminals}).to_string();
        self.report.send(Some(report)).map_err(|_| Error::Closed)
    }

    /// The next event, or `None` after [`ViewersEvent::Unauthorized`].
    pub async fn next(&mut self) -> Option<ViewersEvent> {
        self.events.recv().await
    }
}

impl Gateway {
    /// Registers one window, with a random id. It connects in the background, again and again until the
    /// caller drops it.
    pub async fn viewers(&self) -> Result<Viewers, Error> {
        self.require("terminal-viewers").await?;
        let id = format!("desktop-{:016x}{:016x}", random_bits(), random_bits());
        let (report, reports) = watch::channel(None);
        let (sender, events) = unbounded_channel();
        tokio::spawn(run(self.clone(), id.clone(), reports, sender));
        Ok(Viewers { id, report, events })
    }

    async fn open_viewers(&self, id: &str) -> Result<Socket, Error> {
        let mut url = self.url(&["api", "viewers"])?;
        url.query_pairs_mut().append_pair("viewer", id);
        self.open_socket(url, None).await
    }
}

/// The gateway ignores a terminal's viewer id that it can't read, and would then never let the terminal go.
pub(crate) fn check_viewer_id(id: &str) -> Result<(), Error> {
    let allowed = |c: u8| c.is_ascii_alphanumeric() || c == b'_' || c == b'-';
    if (8..=64).contains(&id.len()) && id.bytes().all(allowed) {
        return Ok(());
    }
    Err(Error::invalid(
        "a viewer id has 8 to 64 letters, digits, _ or -",
    ))
}

async fn run(
    gateway: Gateway,
    id: String,
    reports: watch::Receiver<Option<String>>,
    events: UnboundedSender<ViewersEvent>,
) {
    tokio::select! {
        () = stay_connected(&gateway, &id, reports, &events) => {}
        () = events.closed() => {}
    }
}

/// Connects again and again until the gateway refuses for good.
async fn stay_connected(
    gateway: &Gateway,
    id: &str,
    mut reports: watch::Receiver<Option<String>>,
    events: &UnboundedSender<ViewersEvent>,
) {
    let mut backoff = Backoff::default();
    loop {
        let (error, held) = match gateway.open_viewers(id).await {
            Ok(socket) => {
                let connected = Instant::now();
                let error = exchange(gateway, socket, &mut reports, events).await;
                (error, connected.elapsed())
            }
            Err(error) => (error, Duration::ZERO),
        };
        if error == Error::Unauthorized {
            let _ = events.send(ViewersEvent::Unauthorized);
            return;
        }
        let attempt = backoff.failed(held);
        let _ = events.send(ViewersEvent::Reconnecting { attempt, error });
        sleep(backoff.delay()).await;
    }
}

/// Sends the reports and passes the states on until the connection ends, and gives the reason.
async fn exchange(
    gateway: &Gateway,
    socket: Socket,
    reports: &mut watch::Receiver<Option<String>>,
    events: &UnboundedSender<ViewersEvent>,
) -> Error {
    let (mut sink, mut stream) = socket.split();
    let send = async {
        loop {
            let report = reports.borrow_and_update().clone();
            if let Some(report) = report
                && let Err(error) = sink.send(Message::text(report)).await
            {
                return gateway.broken(error);
            }
            if reports.changed().await.is_err() {
                return Error::Closed;
            }
        }
    };
    let receive = async {
        loop {
            match gateway.next_message(&mut stream).await {
                Ok(Message::Text(text)) => {
                    if let Ok(states) = serde_json::from_str(&text) {
                        let _ = events.send(ViewersEvent::States(states));
                    }
                }
                Ok(Message::Close(_)) => {
                    return Error::network("the gateway closed the connection");
                }
                Ok(_) => {}
                Err(error) => return error,
            }
        }
    };
    let error = tokio::select! {
        error = send => error,
        error = receive => error,
    };
    socket::close(&mut sink).await;
    error
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Viewing;
    use crate::testing::SocketServer;

    #[tokio::test]
    async fn the_last_report_is_sent_again_with_the_same_id() {
        let server = SocketServer::start("terminal-viewers").await;
        let mut viewers = server.gateway.viewers().await.unwrap();
        check_viewer_id(viewers.id()).unwrap();
        let mut first = server.accept().await;
        assert_eq!(first.path, format!("/api/viewers?viewer={}", viewers.id()));
        assert!(!first.header("origin").is_empty());
        viewers.report(&[("ui", false), ("api", true)]).unwrap();
        let report = br#"{"terminals":{"api":true,"ui":false}}"#;
        assert_eq!(first.read().await, report);

        let states = r#"{"terminals": {"api": "free", "ui": "dimmed"}, "closed": ["ui"]}"#;
        first.send(Message::text(states)).await;
        let Some(ViewersEvent::States(states)) = viewers.next().await else {
            panic!("no states");
        };
        assert_eq!(states.terminals["api"], Viewing::Free);
        assert_eq!(states.terminals["ui"], Viewing::Other("dimmed".to_owned()));
        assert_eq!(states.closed, ["ui"]);

        first.close(1001).await;
        let lost = viewers.next().await;
        assert!(matches!(
            lost,
            Some(ViewersEvent::Reconnecting { attempt: 1, .. })
        ));
        let mut second = server.accept().await;
        assert_eq!(second.path, first.path);
        assert_eq!(second.read().await, report);
    }

    #[tokio::test]
    async fn dropping_it_ends_the_connection() {
        let server = SocketServer::start("terminal-viewers").await;
        let viewers = server.gateway.viewers().await.unwrap();
        let mut peer = server.accept().await;
        drop(viewers);
        peer.ended().await;
    }

    #[tokio::test]
    async fn more_than_sixteen_terminals_are_refused_here() {
        let server = SocketServer::start("terminal-viewers").await;
        let viewers = server.gateway.viewers().await.unwrap();
        let names: Vec<String> = (0..17).map(|n| format!("s{n}")).collect();
        let all: Vec<(&str, bool)> = names.iter().map(|n| (n.as_str(), false)).collect();
        assert!(viewers.report(&all[..16]).is_ok());
        assert!(matches!(viewers.report(&all), Err(Error::Invalid { .. })));
    }
}
