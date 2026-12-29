//! `/s/{uid}/ws`: the terminal of one session.

use bytes::Bytes;
use futures_util::stream::{SplitSink, SplitStream};
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::sync::mpsc::{UnboundedReceiver, UnboundedSender, unbounded_channel};
use tokio_tungstenite::tungstenite::Message;

use crate::error::Error;
use crate::gateway::Gateway;
use crate::socket::{self, MAX_MESSAGE, Socket};
use crate::viewers::check_viewer_id;

const INPUT: u8 = b'0';
const RESIZE: u8 = b'1';
const PAUSE: u8 = b'2';
const RESUME: u8 = b'3';

const OUTPUT: u8 = b'0';
const TITLE: u8 = b'1';
const OPTIONS: u8 = b'2';

/// What [`Terminal::next`] gives.
#[derive(Clone, Debug, PartialEq)]
#[non_exhaustive]
pub enum TerminalEvent {
    /// What the terminal prints. It can end in the middle of a character.
    Output(Bytes),
    /// The window's title.
    Title(String),
    /// Options for the program that draws the terminal.
    Options(Value),
    /// The gateway closed the terminal, the last event. An ended session and a hidden terminal that was let
    /// go both have code 1000; the session list and [`ViewerStates::closed`](crate::ViewerStates::closed)
    /// tell them apart.
    Closed { code: Option<u16> },
    /// The connection broke, the last event.
    Failed(Error),
}

/// An open terminal. It never connects again by itself. Dropping it closes the connection and leaves the
/// session running.
#[derive(Debug)]
pub struct Terminal {
    events: UnboundedReceiver<TerminalEvent>,
    sender: TerminalSender,
}

impl Terminal {
    /// The next event, or `None` after [`TerminalEvent::Closed`] or [`TerminalEvent::Failed`].
    ///
    /// Output waits here without a limit, because a connection that isn't read can't answer the gateway's
    /// pings. A caller that falls behind has to call [`TerminalSender::pause`].
    pub async fn next(&mut self) -> Option<TerminalEvent> {
        self.events.recv().await
    }

    /// A handle to type with, which can be cloned and used while another task waits in [`Self::next`].
    pub fn sender(&self) -> TerminalSender {
        self.sender.clone()
    }
}

/// Sends to a [`Terminal`], in order and without waiting. Every call is [`Error::Closed`] once it has ended.
#[derive(Clone, Debug)]
pub struct TerminalSender {
    messages: UnboundedSender<Message>,
}

impl TerminalSender {
    /// Types `bytes`.
    pub fn input(&self, bytes: impl AsRef<[u8]>) -> Result<(), Error> {
        let bytes = bytes.as_ref();
        if bytes.len() >= MAX_MESSAGE {
            return Err(Error::invalid("more input than one message can hold"));
        }
        self.send(INPUT, bytes)
    }

    pub fn resize(&self, columns: u16, rows: u16) -> Result<(), Error> {
        self.send(RESIZE, size(columns, rows)?.as_bytes())
    }

    /// Asks the gateway to hold the output back. What is already on its way still comes.
    pub fn pause(&self) -> Result<(), Error> {
        self.send(PAUSE, &[])
    }

    pub fn resume(&self) -> Result<(), Error> {
        self.send(RESUME, &[])
    }

    fn send(&self, command: u8, content: &[u8]) -> Result<(), Error> {
        let message = [&[command], content].concat();
        let sent = self.messages.send(Message::binary(message));
        sent.map_err(|_| Error::Closed)
    }
}

impl Gateway {
    /// Opens the terminal of the session with this `uid`, from [`Session::uid`](crate::Session::uid) or
    /// [`Node::uid`](crate::Node::uid). A uid never passes to another session, not even one of the same name.
    ///
    /// `viewer_id` is the window's [`Viewers::id`](crate::Viewers::id). Without one the gateway takes the
    /// terminal as shown for as long as it is open. [`Error::Unavailable`] means that the session is not
    /// connected.
    pub async fn terminal(
        &self,
        uid: &str,
        columns: u16,
        rows: u16,
        viewer_id: Option<&str>,
    ) -> Result<Terminal, Error> {
        let size = size(columns, rows)?;
        let mut url = self.url(&["s", uid, "ws"])?;
        if let Some(id) = viewer_id {
            check_viewer_id(id)?;
            url.query_pairs_mut().append_pair("viewer", id);
        }
        self.require("terminal-uid").await?;
        let mut socket = self.open_socket(url, Some("tty")).await?;
        let sent = socket.send(Message::binary(size.into_bytes())).await;
        sent.map_err(|e| self.broken(e))?;
        Ok(self.attach(socket))
    }

    /// Hands the socket to a task of its own, so that pings are answered however slow the caller is.
    fn attach(&self, socket: Socket) -> Terminal {
        let (messages, to_send) = unbounded_channel();
        let (received, events) = unbounded_channel();
        tokio::spawn(run(self.clone(), socket, to_send, received));
        Terminal {
            events,
            sender: TerminalSender { messages },
        }
    }
}

fn size(columns: u16, rows: u16) -> Result<String, Error> {
    if columns == 0 || rows == 0 {
        return Err(Error::invalid(
            "a terminal needs at least one column and row",
        ));
    }
    Ok(json!({"columns": columns, "rows": rows}).to_string())
}

/// Moves messages both ways until the terminal ends or the caller drops it. The two ways don't wait for each
/// other: a program that reads no input must not stop its output.
async fn run(
    gateway: Gateway,
    socket: Socket,
    mut to_send: UnboundedReceiver<Message>,
    received: UnboundedSender<TerminalEvent>,
) {
    let (mut sink, mut stream) = socket.split();
    let end = tokio::select! {
        end = receive(&gateway, &mut stream, &received) => Some(end),
        error = transmit(&gateway, &mut sink, &mut to_send) => Some(TerminalEvent::Failed(error)),
        () = received.closed() => None,
    };
    match end {
        Some(end) => {
            to_send.close();
            let _ = received.send(end);
        }
        None => send_the_rest(&mut sink, &mut to_send).await,
    }
    socket::close(&mut sink).await;
}

/// Passes on what the terminal prints, and gives its last event.
async fn receive(
    gateway: &Gateway,
    stream: &mut SplitStream<Socket>,
    received: &UnboundedSender<TerminalEvent>,
) -> TerminalEvent {
    loop {
        let event = match gateway.next_message(stream).await {
            Ok(Message::Binary(message)) => decode(message),
            Ok(Message::Close(frame)) => {
                let code = frame.map(|f| f.code.into());
                return TerminalEvent::Closed { code };
            }
            Ok(_) => None,
            Err(error) => return TerminalEvent::Failed(error),
        };
        if let Some(event) = event {
            // Nobody listens any more: `run` sees that by itself.
            let _ = received.send(event);
        }
    }
}

/// Sends what the caller types, and gives the error that ends it.
async fn transmit(
    gateway: &Gateway,
    sink: &mut SplitSink<Socket, Message>,
    to_send: &mut UnboundedReceiver<Message>,
) -> Error {
    while let Some(message) = to_send.recv().await {
        if let Err(error) = sink.send(message).await {
            return gateway.broken(error);
        }
    }
    // Every sender is gone, and with them the terminal.
    std::future::pending().await
}

/// What was typed just before the terminal was dropped.
async fn send_the_rest(
    sink: &mut SplitSink<Socket, Message>,
    to_send: &mut UnboundedReceiver<Message>,
) {
    let rest = async {
        while let Ok(message) = to_send.try_recv() {
            sink.send(message).await?;
        }
        Ok::<_, tokio_tungstenite::tungstenite::Error>(())
    };
    let _ = tokio::time::timeout(socket::CLOSE_TIMEOUT, rest).await;
}

/// `None` for a command that this crate doesn't know or can't read.
fn decode(message: Bytes) -> Option<TerminalEvent> {
    let content = message.slice(message.len().min(1)..);
    match *message.first()? {
        OUTPUT => Some(TerminalEvent::Output(content)),
        TITLE => Some(TerminalEvent::Title(
            String::from_utf8_lossy(&content).into_owned(),
        )),
        OPTIONS => serde_json::from_slice(&content)
            .ok()
            .map(TerminalEvent::Options),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use super::*;
    use crate::testing::{SocketServer, TOKEN, serve};

    async fn open(server: &SocketServer) -> (Terminal, crate::testing::Accepted) {
        let opened = server.gateway.terminal("u-1", 120, 40, Some("window-1"));
        let (terminal, accepted) = tokio::join!(opened, server.accept());
        (terminal.unwrap(), accepted)
    }

    #[tokio::test]
    async fn it_opens_and_speaks_as_ttyd_does() {
        let server = SocketServer::start("terminal-uid").await;
        let (mut terminal, mut peer) = open(&server).await;
        assert_eq!(peer.path, "/s/u-1/ws?viewer=window-1");
        assert_eq!(peer.header("authorization"), format!("Bearer {TOKEN}"));
        assert_eq!(peer.header("x-devbox-client"), "desktop/1.4.0");
        assert_eq!(peer.header("origin"), server.origin());
        assert_eq!(peer.header("sec-websocket-protocol"), "tty");
        assert_eq!(peer.read().await, br#"{"columns":120,"rows":40}"#);

        let sender = terminal.sender();
        sender.input("ls\r").unwrap();
        sender.resize(100, 30).unwrap();
        sender.pause().unwrap();
        sender.resume().unwrap();
        for expected in ["0ls\r", r#"1{"columns":100,"rows":30}"#, "2", "3"] {
            assert_eq!(peer.read().await, expected.as_bytes());
        }

        for sent in [&b"0\xc3"[..], b"9new", b"", b"1billing", b"2{\"a\":1}"] {
            peer.send(Message::binary(sent.to_vec())).await;
        }
        peer.close(4001).await;
        let expected = [
            TerminalEvent::Output(Bytes::from_static(b"\xc3")),
            TerminalEvent::Title("billing".to_owned()),
            TerminalEvent::Options(json!({"a": 1})),
            TerminalEvent::Closed { code: Some(4001) },
        ];
        for event in expected {
            assert_eq!(terminal.next().await, Some(event));
        }
        assert_eq!(sender.input("x"), Err(Error::Closed));
        assert_eq!(terminal.next().await, None);
    }

    #[tokio::test]
    async fn pings_are_answered_while_paused_and_unread() {
        let server = SocketServer::start("terminal-uid").await;
        let (terminal, mut peer) = open(&server).await;
        peer.read().await;
        terminal.sender().pause().unwrap();
        assert_eq!(peer.read().await, b"2");
        peer.send(Message::binary(b"0late output".to_vec())).await;
        peer.send(Message::Ping(Bytes::from_static(b"still there?")))
            .await;
        let pong = Message::Pong(Bytes::from_static(b"still there?"));
        assert_eq!(peer.next().await, pong);
    }

    #[tokio::test]
    async fn dropping_it_sends_the_last_keys_and_closes() {
        let server = SocketServer::start("terminal-uid").await;
        let (terminal, mut peer) = open(&server).await;
        peer.read().await;
        let sender = terminal.sender();
        sender.input("last").unwrap();
        drop(terminal);
        assert_eq!(peer.read().await, b"0last");
        assert!(matches!(peer.next().await, Message::Close(_)));
        // The sender that is left does not keep it open.
        drop(sender);
    }

    #[tokio::test]
    async fn a_lost_connection_is_a_failure() {
        let server = SocketServer::start("terminal-uid").await;
        let (mut terminal, peer) = open(&server).await;
        drop(peer);
        let end = terminal.next().await;
        assert!(
            matches!(end, Some(TerminalEvent::Failed(Error::Network { .. }))),
            "{end:?}"
        );
        assert_eq!(terminal.next().await, None);
    }

    #[tokio::test]
    async fn an_old_gateway_gets_no_terminal_request() {
        let server = serve(vec![(200, r#"{"features": ["answer"]}"#.to_owned())]).await;
        let opened = server.gateway.terminal("u-1", 120, 40, None).await;
        let feature = "terminal-uid".to_owned();
        assert_eq!(opened.err(), Some(Error::MissingFeature { feature }));
        assert_eq!(server.requests().await.len(), 1);
    }

    #[tokio::test]
    async fn a_wrong_size_or_viewer_is_refused_here() {
        let gateway = crate::testing::gateway("https://devbox.example.com");
        for (columns, rows, viewer) in [(0, 40, None), (120, 0, None), (120, 40, Some("a b"))] {
            let opened = gateway.terminal("u-1", columns, rows, viewer).await;
            assert!(matches!(opened.err(), Some(Error::Invalid { .. })));
        }
    }

    static LOGGED: Mutex<String> = Mutex::new(String::new());

    struct Capture;

    impl log::Log for Capture {
        fn enabled(&self, _: &log::Metadata<'_>) -> bool {
            true
        }

        fn log(&self, record: &log::Record<'_>) {
            let mut logged = LOGGED.lock().unwrap();
            *logged += &format!("{} {}\n", record.target(), record.args());
        }

        fn flush(&self) {}
    }

    #[tokio::test]
    async fn neither_the_token_nor_the_keys_are_logged() {
        log::set_logger(&Capture).unwrap();
        log::set_max_level(log::LevelFilter::Trace);
        let server = SocketServer::start("terminal-uid").await;
        let (terminal, mut peer) = open(&server).await;
        peer.read().await;
        terminal.sender().input("typed-password").unwrap();
        peer.read().await;
        let logged = LOGGED.lock().unwrap().clone();
        assert!(logged.contains("tungstenite"), "nothing was captured");
        assert!(!logged.contains(TOKEN), "{logged}");
        assert!(!logged.contains("typed-password"), "{logged}");
    }
}
