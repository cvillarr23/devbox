//! Terminals against a small gateway on this machine, which the test drives by hand.

use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::broadcast;
use tokio::sync::mpsc::{UnboundedReceiver, UnboundedSender, unbounded_channel};
use tokio::task::{JoinHandle, JoinSet};
use tokio::time::timeout;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::tungstenite::handshake::server::{ErrorResponse, Request, Response};
use tokio_tungstenite::tungstenite::http::HeaderValue;
use tokio_tungstenite::tungstenite::protocol::CloseFrame;
use tokio_tungstenite::{WebSocketStream, accept_async, accept_hdr_async};
use uuid::Uuid;

use super::*;

const LIMIT: Duration = Duration::from_secs(20);
/// Long enough for a wrong step to show, and shorter than the first wait before another attempt.
const QUIET: Duration = Duration::from_millis(400);
const SIZE: Size = Size {
    columns: 80,
    rows: 24,
};
const INFO: &str = r#"{"version": "0.32.92", "features": ["events-stream", "terminal-uid"]}"#;
const INFO_WITH_VIEWERS: &str =
    r#"{"version": "0.32.92", "features": ["events-stream", "terminal-uid", "terminal-viewers"]}"#;

type Socket = WebSocketStream<TcpStream>;

async fn soon<T>(what: impl Future<Output = T>) -> T {
    timeout(LIMIT, what).await.expect("it did not come")
}

fn node(uid: &str, connection: &str) -> String {
    format!(r#"{{"name": "api", "uid": "{uid}", "connection": "{connection}"}}"#)
}

/// The event that gives `api` this node, or takes it away with `null`.
fn event(kind: &str, node: &str) -> String {
    format!("event: {kind}\ndata: {{\"rev\": 1, \"nodes\": {{\"api\": {node}}}}}\n\n")
}

/// What every connection of the gateway shares.
struct Wire {
    info: &'static str,
    /// The first event of each stream.
    snapshot: Mutex<String>,
    events: broadcast::Sender<String>,
    terminals: UnboundedSender<Socket>,
    viewers: UnboundedSender<Socket>,
    reconnects: UnboundedSender<String>,
}

struct Server {
    port: u16,
    wire: Arc<Wire>,
    terminals: UnboundedReceiver<Socket>,
    viewers: UnboundedReceiver<Socket>,
    reconnects: UnboundedReceiver<String>,
    task: JoinHandle<()>,
}

impl Server {
    async fn start(snapshot: String) -> Self {
        Self::start_with(INFO, snapshot).await
    }

    async fn start_with(info: &'static str, snapshot: String) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let (opened, terminals) = unbounded_channel();
        let (watching, viewers) = unbounded_channel();
        let (asked, reconnects) = unbounded_channel();
        let wire = Arc::new(Wire {
            info,
            snapshot: Mutex::new(snapshot),
            events: broadcast::Sender::new(16),
            terminals: opened,
            viewers: watching,
            reconnects: asked,
        });
        let task = tokio::spawn(accept(listener, wire.clone()));
        Self {
            port,
            wire,
            terminals,
            viewers,
            reconnects,
            task,
        }
    }

    fn send(&self, event: String) {
        self.wire.events.send(event).unwrap();
    }

    /// The next terminal that the app opens, after the size it starts with.
    async fn terminal(&mut self) -> (Socket, String) {
        let mut socket = soon(self.terminals.recv()).await.unwrap();
        let size = read(&mut socket).await;
        (socket, size)
    }

    /// Until the app reads the events. A pane shows its first state before that.
    async fn is_streaming(&self) {
        let connected = async {
            while self.wire.events.receiver_count() == 0 {
                tokio::time::sleep(Duration::from_millis(5)).await;
            }
        };
        soon(connected).await;
    }

    async fn opens_nothing(&mut self) {
        assert!(timeout(QUIET, self.terminals.recv()).await.is_err());
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        self.task.abort();
    }
}

async fn accept(listener: TcpListener, wire: Arc<Wire>) {
    let mut connections = JoinSet::new();
    while let Ok((stream, _)) = listener.accept().await {
        connections.spawn(answer(stream, wire.clone()));
    }
}

async fn answer(stream: TcpStream, wire: Arc<Wire>) {
    let mut start = [0; 16];
    while matches!(stream.peek(&mut start).await, Ok(1..16)) {
        tokio::task::yield_now().await;
    }
    if start.starts_with(b"GET /s/") {
        let _ = wire.terminals.send(accept_terminal(stream).await);
    } else if start == *b"GET /api/viewers" {
        let _ = wire.viewers.send(accept_async(stream).await.unwrap());
    } else {
        answer_request(stream, wire).await;
    }
}

async fn accept_terminal(stream: TcpStream) -> Socket {
    #[allow(clippy::result_large_err)] // the library's own type
    let as_tty = |_: &Request, mut response: Response| -> Result<_, ErrorResponse> {
        let tty = HeaderValue::from_static("tty");
        response.headers_mut().insert("sec-websocket-protocol", tty);
        Ok(response)
    };
    accept_hdr_async(stream, as_tty).await.unwrap()
}

async fn answer_request(mut stream: TcpStream, wire: Arc<Wire>) {
    let mut head = Vec::new();
    while !head.windows(4).any(|w| w == b"\r\n\r\n") {
        if !matches!(stream.read_buf(&mut head).await, Ok(1..)) {
            return;
        }
    }
    let head = String::from_utf8_lossy(&head).into_owned();
    match head.split(' ').nth(1).unwrap_or_default() {
        "/api/events" => stream_events(stream, wire).await,
        "/api/info" => reply(stream, wire.info).await,
        path => {
            let _ = wire.reconnects.send(path.to_owned());
            reply(stream, "{}").await;
        }
    }
}

async fn reply(mut stream: TcpStream, body: &str) {
    let length = body.len();
    let head = format!("HTTP/1.1 200 X\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n");
    let _ = stream.write_all((head + body).as_bytes()).await;
}

async fn stream_events(mut stream: TcpStream, wire: Arc<Wire>) {
    let mut events = wire.events.subscribe();
    let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n";
    let mut next = head.to_owned() + &wire.snapshot.lock().unwrap();
    while stream.write_all(next.as_bytes()).await.is_ok() {
        match events.recv().await {
            Ok(event) => next = event,
            Err(_) => return,
        }
    }
}

async fn read(socket: &mut Socket) -> String {
    let message = soon(socket.next()).await.unwrap().unwrap();
    message.into_text().unwrap().to_string()
}

async fn print(socket: &mut Socket, text: &str) {
    let message = Message::binary(format!("0{text}").into_bytes());
    socket.send(message).await.unwrap();
}

async fn close(mut socket: Socket, code: u16) {
    let frame = CloseFrame {
        code: code.into(),
        reason: "".into(),
    };
    let _ = socket.close(Some(frame)).await;
}

/// The app with one gateway, which needs no token and so no keychain.
struct App {
    folder: PathBuf,
    gateways: Gateways,
    terminals: Terminals,
}

impl App {
    fn new(server: &Server) -> Self {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        std::fs::create_dir(&folder).unwrap();
        let file = folder.join("gateways.toml");
        let port = server.port;
        let list = format!(
            "[[gateway]]\nid = \"g\"\nlabel = \"g\"\nbase_url = \"http://127.0.0.1:{port}\"\nauth = \"proxy\"\n"
        );
        std::fs::write(&file, list).unwrap();
        Self {
            folder,
            gateways: Gateways::open(file),
            terminals: Terminals::default(),
        }
    }

    fn open(&self, uid: &str) -> Page {
        let (sender, shown) = unbounded_channel();
        let show = move |what| {
            let _ = sender.send(what);
        };
        let gateways = self.gateways.clone();
        let pane = self.terminals.open(gateways, session(uid), SIZE, show);
        Page { pane, shown }
    }
}

impl Drop for App {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.folder);
    }
}

fn session(uid: &str) -> Session {
    Session {
        gateway: "g".to_owned(),
        uid: uid.to_owned(),
    }
}

/// What the page gets for one pane.
struct Page {
    pane: u32,
    shown: UnboundedReceiver<Shown>,
}

impl Page {
    async fn next(&mut self) -> Option<Shown> {
        soon(self.shown.recv()).await
    }

    /// Reads up to this state, and gives the output on the way.
    async fn until(&mut self, state: State) -> String {
        let mut output = Vec::new();
        loop {
            match self.next().await {
                Some(Shown::State(now)) if now == state => break,
                Some(Shown::Output(bytes)) => output.extend(bytes),
                Some(Shown::State(_)) => {}
                None => panic!("the pane ended before {state:?}"),
            }
        }
        String::from_utf8(output).unwrap()
    }

    async fn until_over(&mut self) {
        while self.next().await.is_some() {}
    }

    /// The task is gone, so nothing comes any more.
    async fn is_over(&mut self) {
        assert_eq!(self.next().await, None);
    }
}

#[tokio::test]
async fn output_and_input_pass_through_in_order() {
    let mut server = Server::start(event("snapshot", &node("u1", "connected"))).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    let (mut socket, size) = server.terminal().await;
    assert_eq!(size, r#"{"columns":80,"rows":24}"#);
    page.until(State::Open { connection: 1 }).await;
    print(&mut socket, "hello").await;
    assert_eq!(page.next().await, Some(Shown::Output(b"hello".to_vec())));

    let larger = Size {
        columns: 120,
        rows: 40,
    };
    let sent = [
        Command::Input("ls\r".to_owned()),
        Command::Resize(larger),
        Command::Resize(larger),
        Command::Pause {
            connection: 0,
            paused: true,
        },
        Command::Pause {
            connection: 1,
            paused: true,
        },
        Command::Pause {
            connection: 1,
            paused: false,
        },
    ];
    for command in sent {
        app.terminals.send(page.pane, command);
    }
    // The same size goes out again: the gateway ignores one that comes while the terminal is view-only.
    // Another connection's pause is left out.
    let resize = r#"1{"columns":120,"rows":40}"#;
    for message in ["0ls\r", resize, resize, "2", "3"] {
        assert_eq!(read(&mut socket).await, message);
    }
}

#[tokio::test]
async fn a_lost_terminal_connects_again_with_the_size_it_has_now() {
    let mut server = Server::start(event("snapshot", &node("u1", "connected"))).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    let (mut socket, _) = server.terminal().await;
    print(&mut socket, "last words").await;
    close(socket, 1012).await;
    let output = page.until(State::Retrying { problem: None }).await;
    assert_eq!(output, "last words");

    let size = Size {
        columns: 100,
        rows: 30,
    };
    app.terminals.send(page.pane, Command::Resize(size));
    let (_socket, size) = server.terminal().await;
    assert_eq!(size, r#"{"columns":100,"rows":30}"#);
    page.until(State::Open { connection: 2 }).await;
}

#[tokio::test]
async fn an_ended_session_is_final_even_when_another_takes_its_name() {
    let mut server = Server::start(event("snapshot", &node("u1", "connected"))).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    let (socket, _) = server.terminal().await;
    server.send(event("patch", &node("u2", "connected")));
    close(socket, 1000).await;
    page.until(State::Ended).await;
    page.is_over().await;
    server.opens_nothing().await;
}

#[tokio::test]
async fn a_session_that_is_not_connected_waits_for_the_user() {
    let mut server = Server::start(event("snapshot", &node("u1", "disconnected"))).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    page.until(State::Disconnected).await;
    server.opens_nothing().await;

    reconnect(&app.gateways, &session("u1")).await.unwrap();
    let asked = soon(server.reconnects.recv()).await.unwrap();
    assert_eq!(asked, "/api/sessions/api/reconnect");
    release_typing(&app.gateways, &session("u0"), "h")
        .await
        .unwrap(); // ended: nothing is asked
    take_typing(&app.gateways, &session("u1"), "h")
        .await
        .unwrap();
    let asked = soon(server.reconnects.recv()).await.unwrap();
    assert_eq!(asked, "/api/sessions/api/typing");
    server.send(event("patch", &node("u1", "starting")));
    page.until(State::Starting).await;
    server.send(event("patch", &node("u1", "connected")));
    server.terminal().await;
}

#[tokio::test]
async fn an_empty_first_list_does_not_end_a_session() {
    let empty = "event: snapshot\ndata: {\"rev\": 0, \"nodes\": {}}\n\n";
    let mut server = Server::start(empty.to_owned()).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    page.until(State::GatewayAway).await;
    server.is_streaming().await;
    server.send(event("patch", &node("u1", "connected")));
    server.terminal().await;
    page.until(State::Open { connection: 1 }).await;
}

#[tokio::test]
async fn a_list_that_stays_empty_ends_the_session() {
    let empty = "event: snapshot\ndata: {\"rev\": 0, \"nodes\": {}}\n\n";
    let server = Server::start(empty.to_owned()).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    page.until(State::Ended).await;
    page.is_over().await;
}

#[tokio::test]
async fn a_closed_pane_lets_go_of_the_terminal() {
    let mut server = Server::start(event("snapshot", &node("u1", "connected"))).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    let mut other = app.open("u1");
    let (mut first, _) = server.terminal().await;
    let (mut second, _) = server.terminal().await;
    app.terminals.close(page.pane);
    page.until_over().await;
    app.terminals.close_all();
    other.until_over().await;
    for socket in [&mut first, &mut second] {
        while let Some(Ok(_)) = soon(socket.next()).await {}
    }
}

async fn say(viewers: &mut Socket, states: &str) {
    let text = format!(r#"{{"terminals": {{"api": "{states}"}}, "closed": []}}"#);
    viewers.send(Message::text(text)).await.unwrap();
}

#[tokio::test]
async fn a_hidden_terminal_lets_go_and_comes_back_when_it_may() {
    let snapshot = event("snapshot", &node("u1", "connected"));
    let mut server = Server::start_with(INFO_WITH_VIEWERS, snapshot).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    let mut viewers = soon(server.viewers.recv()).await.unwrap();
    assert_eq!(read(&mut viewers).await, r#"{"terminals":{"api":true}}"#);
    let (socket, _) = server.terminal().await;

    app.terminals.show(page.pane, false);
    assert_eq!(read(&mut viewers).await, r#"{"terminals":{"api":false}}"#);
    close(socket, 1000).await;
    page.until(State::LetGo).await;
    say(&mut viewers, "shown").await;
    server.opens_nothing().await;

    say(&mut viewers, "free").await;
    let (socket, _) = server.terminal().await;
    page.until(State::Open { connection: 2 }).await;
    say(&mut viewers, "recent").await;
    server.opens_nothing().await; // and what is connected stays
    close(socket, 1000).await;
    page.until(State::LetGo).await;

    app.terminals.show(page.pane, true);
    assert_eq!(read(&mut viewers).await, r#"{"terminals":{"api":true}}"#);
    server.terminal().await;
    page.until(State::Open { connection: 3 }).await;
}

#[tokio::test]
async fn a_gateway_without_viewers_gets_a_hidden_terminal_closed() {
    let mut server = Server::start(event("snapshot", &node("u1", "connected"))).await;
    let app = App::new(&server);
    let mut page = app.open("u1");
    let (mut socket, _) = server.terminal().await;
    app.terminals.show(page.pane, false);
    while let Some(Ok(_)) = soon(socket.next()).await {}
    page.until(State::LetGo).await;
    server.opens_nothing().await;
    app.terminals.show(page.pane, true);
    server.terminal().await;
}

#[tokio::test]
async fn the_seventeenth_terminal_ends_the_one_shown_least_recently() {
    let server = Server::start(event("snapshot", &node("u1", "disconnected"))).await;
    let app = App::new(&server);
    let mut pages: Vec<Page> = (0..16).map(|_| app.open("u1")).collect();
    for page in &pages {
        app.terminals.show(page.pane, false);
    }
    app.open("u1");
    pages[0].until(State::LeftOut).await;
    pages[0].is_over().await;
    assert_eq!(app.terminals.panes.lock().unwrap().len(), 16);
}

#[test]
fn a_size_of_zero_is_refused() {
    for (columns, rows) in [(0, 24), (80, 0)] {
        assert!(matches!(
            Size::new(columns, rows),
            Err(Problem::Invalid { .. })
        ));
    }
}
