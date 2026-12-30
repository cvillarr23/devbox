//! The browser's screen against a small gateway on this machine.

use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::mpsc::UnboundedReceiver;
use tokio::task::{JoinHandle, JoinSet};
use tokio::time::timeout;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{WebSocketStream, accept_async};
use uuid::Uuid;

use super::*;

const LIMIT: Duration = Duration::from_secs(20);
const INFO: &str = r#"{"version": "0.33.0", "features": ["events-stream", "browser", "ports"]}"#;
const WITHOUT_BROWSER: &str = r#"{"version": "0.33.0", "features": ["events-stream"]}"#;
const SNAPSHOT: &str = "event: snapshot\ndata: {\"rev\": 1, \"nodes\": {\"api\": {\"name\": \"api\", \"uid\": \"u1\"}}}\n\n";

type Socket = WebSocketStream<TcpStream>;

async fn soon<T>(what: impl Future<Output = T>) -> T {
    timeout(LIMIT, what).await.expect("it did not come")
}

struct Wire {
    info: &'static str,
    running: AtomicBool,
    screens: UnboundedSender<Socket>,
    /// The requests that change something.
    asked: Mutex<Vec<String>>,
}

struct Server {
    port: u16,
    wire: Arc<Wire>,
    screens: UnboundedReceiver<Socket>,
    task: JoinHandle<()>,
}

impl Server {
    async fn start(info: &'static str, running: bool) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let (opened, screens) = unbounded_channel();
        let wire = Arc::new(Wire {
            info,
            running: AtomicBool::new(running),
            screens: opened,
            asked: Mutex::default(),
        });
        let task = tokio::spawn(accept(listener, wire.clone()));
        Self {
            port,
            wire,
            screens,
            task,
        }
    }

    async fn screen(&mut self) -> Socket {
        soon(self.screens.recv()).await.unwrap()
    }

    fn asked(&self) -> Vec<String> {
        self.wire.asked.lock().unwrap().clone()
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
    let mut start = [0; 13];
    while matches!(stream.peek(&mut start).await, Ok(1..13)) {
        tokio::task::yield_now().await;
    }
    if start == *b"GET /browser/" {
        let _ = wire.screens.send(accept_async(stream).await.unwrap());
    } else {
        answer_request(stream, wire).await;
    }
}

async fn answer_request(mut stream: TcpStream, wire: Arc<Wire>) {
    let mut head = Vec::new();
    while !head.windows(4).any(|w| w == b"\r\n\r\n") {
        if !matches!(stream.read_buf(&mut head).await, Ok(1..)) {
            return;
        }
    }
    let head = String::from_utf8_lossy(&head).into_owned();
    let request = head.split(" HTTP/").next().unwrap();
    match request {
        "GET /api/events" => stream_events(stream).await,
        "GET /api/info" => reply(stream, wire.info).await,
        "GET /api/browser" => reply(stream, &status(&wire)).await,
        _ => {
            wire.asked.lock().unwrap().push(request.to_owned());
            wire.running
                .store(!request.starts_with("DELETE"), Ordering::Relaxed);
            reply(stream, &status(&wire)).await;
        }
    }
}

fn status(wire: &Wire) -> String {
    let running = wire.running.load(Ordering::Relaxed);
    format!(r#"{{"running": {running}, "available": true}}"#)
}

async fn reply(mut stream: TcpStream, body: &str) {
    let length = body.len();
    let head = format!("HTTP/1.1 200 X\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n");
    let _ = stream.write_all((head + body).as_bytes()).await;
}

async fn stream_events(mut stream: TcpStream) {
    let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n";
    let _ = stream
        .write_all((head.to_owned() + SNAPSHOT).as_bytes())
        .await;
    std::future::pending::<()>().await;
}

/// The app with one gateway, which needs no token and so no keychain.
struct App {
    folder: PathBuf,
    gateways: Gateways,
    screens: Screens,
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
            screens: Screens::default(),
        }
    }

    fn open(&self) -> (u32, UnboundedReceiver<Shown>) {
        let (sender, shown) = unbounded_channel();
        let show = move |what| {
            let _ = sender.send(what);
        };
        let gateways = self.gateways.clone();
        (self.screens.open(gateways, "g".to_owned(), show), shown)
    }

    /// Until the gateway told the app about its features and sessions.
    async fn is_connected(&self) {
        let mut changes = self.gateways.changes();
        let known = async {
            while self.gateways.named("g", "u1").is_err() {
                changes.changed().await.unwrap();
            }
        };
        soon(known).await;
    }
}

impl Drop for App {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.folder);
    }
}

async fn is_closed(mut socket: Socket) {
    let end = async { while let Some(Ok(_)) = socket.next().await {} };
    soon(end).await;
}

#[tokio::test]
async fn the_screen_opens_and_bytes_go_both_ways() {
    let mut server = Server::start(INFO, true).await;
    let app = App::new(&server);
    let (pane, mut shown) = app.open();
    let mut socket = server.screen().await;
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(State::Open)));

    socket.send(Message::binary(b"RFB".to_vec())).await.unwrap();
    assert_eq!(
        soon(shown.recv()).await,
        Some(Shown::Bytes(b"RFB".to_vec()))
    );
    app.screens.send(pane, vec![3, 0]);
    app.screens.send(pane, vec![5]);
    for expected in [&[3, 0][..], &[5]] {
        let message = soon(socket.next()).await.unwrap().unwrap();
        assert_eq!(message.into_data(), expected);
    }
    app.screens.close(pane);
    is_closed(socket).await;
}

#[tokio::test]
async fn a_browser_that_does_not_run_is_not_started() {
    let server = Server::start(INFO, false).await;
    let app = App::new(&server);
    let (_, mut shown) = app.open();
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(State::Stopped)));
    assert_eq!(soon(shown.recv()).await, None);
    assert!(server.asked().is_empty());
}

#[tokio::test]
async fn a_gateway_without_a_browser_says_so() {
    let server = Server::start(WITHOUT_BROWSER, true).await;
    let app = App::new(&server);
    let (_, mut shown) = app.open();
    let state = State::Unavailable;
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(state)));
}

#[tokio::test]
async fn a_lost_screen_says_why() {
    let mut server = Server::start(INFO, true).await;
    let app = App::new(&server);
    let (_, mut shown) = app.open();
    let socket = server.screen().await;
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(State::Open)));
    drop(socket);
    let end = soon(shown.recv()).await;
    let lost = |problem: &Problem| matches!(problem, Problem::Network { .. });
    assert!(
        matches!(&end, Some(Shown::State(State::Lost { problem })) if lost(problem)),
        "{end:?}"
    );
}

#[tokio::test]
async fn a_page_that_loads_again_closes_every_screen() {
    let mut server = Server::start(INFO, true).await;
    let app = App::new(&server);
    let (_, mut shown) = app.open();
    let socket = server.screen().await;
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(State::Open)));
    app.screens.close_all();
    is_closed(socket).await;
}

#[tokio::test]
async fn removing_the_gateway_ends_its_screen() {
    let mut server = Server::start(INFO, true).await;
    let app = App::new(&server);
    let (_, mut shown) = app.open();
    let socket = server.screen().await;
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(State::Open)));
    app.gateways.forget("g");
    let problem = Problem::Removed;
    let lost = State::Lost { problem };
    assert_eq!(soon(shown.recv()).await, Some(Shown::State(lost)));
    is_closed(socket).await;
}

#[tokio::test]
async fn the_browser_and_a_port_are_asked_for_on_the_right_paths() {
    let server = Server::start(INFO, false).await;
    let app = App::new(&server);
    app.is_connected().await;
    assert_eq!(app.gateways.start_browser("g").await, Ok(()));
    assert_eq!(app.gateways.stop_browser("g").await, Ok(()));
    assert_eq!(app.gateways.open_port("g", "u1", 5173).await, Ok(()));
    let gone = app.gateways.open_port("g", "gone", 5173).await;
    assert_eq!(gone, Err(Problem::Ended));
    assert_eq!(
        server.asked(),
        [
            "POST /api/browser",
            "DELETE /api/browser",
            "POST /api/sessions/api/ports/5173/open",
        ]
    );
}
