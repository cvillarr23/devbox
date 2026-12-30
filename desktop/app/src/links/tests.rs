//! Links against a small gateway on this machine and an opener that only notes what it was given.

use std::path::PathBuf;

use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::broadcast;
use tokio::sync::mpsc::{UnboundedReceiver, unbounded_channel};
use tokio::task::{JoinHandle, JoinSet};
use tokio::time::timeout;
use uuid::Uuid;

use super::*;

const LIMIT: Duration = Duration::from_secs(20);
/// Long enough for a wrong step to show.
const QUIET: Duration = Duration::from_millis(300);
const FAST: Duration = Duration::from_millis(50);
/// Longer than a test takes, so that a wait which shouldn't be there shows.
const HEAD_START: Duration = Duration::from_secs(3);
const INFO: &str = r#"{"version": "0.32.92", "features": ["events-stream", "terminal-uid"]}"#;
const URL: &str = "https://example.com/";

/// The links of the gateway's only session, `api`, with the gateway's own rules for a claim.
#[derive(Default)]
struct Queue {
    links: Vec<Value>,
    /// How many of the next requests of a kind fail: `links`, `claim` or `ack`.
    failing: Vec<&'static str>,
    acks: Vec<String>,
    lists: usize,
}

impl Queue {
    fn answer(&mut self, request: &str) -> (u16, String) {
        let path = request.split(' ').nth(1).unwrap_or_default();
        let kind = path.split('?').next().unwrap().rsplit('/').next().unwrap();
        self.lists += usize::from(kind == "links");
        if let Some(at) = self.failing.iter().position(|failing| *failing == kind) {
            self.failing.remove(at);
            return (500, "{}".to_owned());
        }
        let body = request.split_once("\r\n\r\n").map(|(_, body)| body);
        let body: Value = serde_json::from_str(body.unwrap_or_default()).unwrap_or_default();
        let answer = match kind {
            "links" => json!({"links": self.waiting()}),
            "claim" => self.claim(&body),
            "ack" => self.ack(&body),
            _ => return (404, "{}".to_owned()),
        };
        (200, answer.to_string())
    }

    fn waiting(&self) -> Vec<Value> {
        let waits = |link: &&Value| link["status"] != "opened";
        self.links.iter().filter(waits).cloned().collect()
    }

    fn link(&mut self, body: &Value) -> &mut Value {
        let mut links = self.links.iter_mut();
        links.find(|link| link["id"] == body["id"]).unwrap()
    }

    fn claim(&mut self, body: &Value) -> Value {
        let link = self.link(body);
        if matches!(link["status"].as_str(), Some("opened" | "claimed")) {
            return json!({"claimed": false});
        }
        link["status"] = "claimed".into();
        link["owner"] = body["viewer"].clone();
        json!({"claimed": true, "url": link["url"]})
    }

    fn ack(&mut self, body: &Value) -> Value {
        let link = self.link(body);
        assert_eq!(link["owner"], body["viewer"]);
        link["status"] = body["status"].clone();
        self.acks.push(body["status"].as_str().unwrap().to_owned());
        json!({"status": body["status"]})
    }
}

struct Server {
    port: u16,
    queue: Arc<Mutex<Queue>>,
    events: broadcast::Sender<String>,
    task: JoinHandle<()>,
}

impl Server {
    async fn start() -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let queue = Arc::new(Mutex::new(Queue::default()));
        let events = broadcast::Sender::new(16);
        let task = tokio::spawn(accept(listener, queue.clone(), events.clone()));
        Self {
            port,
            queue,
            events,
            task,
        }
    }

    fn queue(&self) -> MutexGuard<'_, Queue> {
        self.queue.lock().unwrap()
    }

    /// Queues a link as the gateway does, before anybody hears of it.
    fn add(&self, id: &str, url: &str) {
        self.queue().links.push(json!({
            "id": id, "session": "api", "url": url, "status": "pending", "can_claim": true,
        }));
    }

    /// Tells of a link with the event that comes at once.
    fn announce(&self, id: &str) {
        let data = json!({"session": "api", "id": id, "created_at": 1});
        self.send(format!("event: link\ndata: {data}\n\n"));
    }

    /// Tells of links with the session's node, which comes a little later.
    fn list(&self, ids: &[&str]) {
        self.send(event("patch", ids));
    }

    fn send(&self, event: String) {
        self.events.send(event).unwrap();
    }

    async fn acks(&self, count: usize) -> Vec<String> {
        let there = async {
            while self.queue().acks.len() < count {
                tokio::time::sleep(Duration::from_millis(5)).await;
            }
        };
        soon(there).await;
        self.queue().acks.clone()
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        self.task.abort();
    }
}

async fn soon<T>(what: impl Future<Output = T>) -> T {
    timeout(LIMIT, what).await.expect("it did not come")
}

fn event(kind: &str, ids: &[&str]) -> String {
    let node = json!({"name": "api", "uid": "u1", "title": "The API", "link_ids": ids});
    let data = json!({"rev": 1, "nodes": {"api": node}});
    format!("event: {kind}\ndata: {data}\n\n")
}

async fn accept(
    listener: TcpListener,
    queue: Arc<Mutex<Queue>>,
    events: broadcast::Sender<String>,
) {
    let mut connections = JoinSet::new();
    while let Ok((stream, _)) = listener.accept().await {
        connections.spawn(answer(stream, queue.clone(), events.clone()));
    }
}

async fn answer(
    mut stream: TcpStream,
    queue: Arc<Mutex<Queue>>,
    events: broadcast::Sender<String>,
) {
    let request = read(&mut stream).await;
    if request.starts_with("GET /api/events") {
        return stream_events(stream, events).await;
    }
    let (status, body) = if request.starts_with("GET /api/info") {
        (200, INFO.to_owned())
    } else {
        queue.lock().unwrap().answer(&request)
    };
    let length = body.len();
    let head =
        format!("HTTP/1.1 {status} X\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n");
    let _ = stream.write_all((head + &body).as_bytes()).await;
}

/// A request with its body, which is JSON when there is one.
async fn read(stream: &mut TcpStream) -> String {
    let mut bytes = Vec::new();
    loop {
        let text = String::from_utf8_lossy(&bytes).into_owned();
        if let Some((head, body)) = text.split_once("\r\n\r\n")
            && (head.starts_with("GET ") || serde_json::from_str::<Value>(body).is_ok())
        {
            return text;
        }
        if !matches!(stream.read_buf(&mut bytes).await, Ok(1..)) {
            return text;
        }
    }
}

async fn stream_events(mut stream: TcpStream, events: broadcast::Sender<String>) {
    let mut events = events.subscribe();
    let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n";
    let mut next = head.to_owned() + &event("snapshot", &[]);
    while stream.write_all(next.as_bytes()).await.is_ok() {
        match events.recv().await {
            Ok(event) => next = event,
            Err(_) => return,
        }
    }
}

#[derive(Default)]
struct Browser {
    opened: Mutex<Vec<String>>,
    fails: Mutex<bool>,
}

impl Opener for Browser {
    fn open(&self, url: &Url) -> Result<(), String> {
        self.opened.lock().unwrap().push(url.to_string());
        match *self.fails.lock().unwrap() {
            true => Err("no browser".to_owned()),
            false => Ok(()),
        }
    }
}

struct App {
    folder: PathBuf,
    links: Links,
    browser: Arc<Browser>,
    notes: UnboundedReceiver<Note>,
    task: JoinHandle<()>,
}

impl App {
    /// The app when it has read the gateway's first list.
    async fn start(server: &Server, claim_for: ClaimFor) -> Self {
        Self::with_window(server, claim_for, true).await
    }

    async fn with_window(server: &Server, claim_for: ClaimFor, in_use: bool) -> Self {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        std::fs::create_dir(&folder).unwrap();
        let file = folder.join("gateways.toml");
        let port = server.port;
        let list = format!(
            "[[gateway]]\nid = \"g\"\nlabel = \"g\"\nbase_url = \"http://127.0.0.1:{port}\"\nauth = \"proxy\"\n"
        );
        std::fs::write(&file, list).unwrap();
        let gateways = Gateways::open(file);
        let mut changes = gateways.changes();
        let known = |state: &devbox_client::State| state.get("u1").is_some();
        while gateways.with_state("g", known) != Some(true) {
            soon(changes.changed()).await.unwrap();
        }
        let browser = Arc::new(Browser::default());
        let (sender, notes) = unbounded_channel();
        let tell = move |note| {
            let _ = sender.send(note);
        };
        let viewer = "viewer-1".to_owned();
        let pace = Pace {
            retry: FAST,
            head_start: HEAD_START,
        };
        let opener = browser.clone();
        let links = Links::new(
            gateways,
            viewer,
            claim_for,
            opener,
            tell,
            move || in_use,
            pace,
        );
        let task = tokio::spawn(links.clone().follow());
        Self {
            folder,
            links,
            browser,
            notes,
            task,
        }
    }

    async fn note(&mut self) -> Note {
        soon(self.notes.recv()).await.unwrap()
    }

    async fn tells_nothing(&mut self) {
        assert!(timeout(QUIET, self.notes.recv()).await.is_err());
    }

    fn opened(&self) -> Vec<String> {
        self.browser.opened.lock().unwrap().clone()
    }
}

impl Drop for App {
    fn drop(&mut self) {
        self.task.abort();
        let _ = std::fs::remove_dir_all(&self.folder);
    }
}

fn session() -> Key {
    Key {
        gateway: "g".to_owned(),
        uid: "u1".to_owned(),
    }
}

#[tokio::test]
async fn a_link_is_opened_once_and_the_gateway_hears_of_it() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    server.add("l1", URL);
    server.announce("l1");
    server.list(&["l1"]);
    let expected = Note {
        gateway: "g".to_owned(),
        uid: "u1".to_owned(),
        session: "The API".to_owned(),
        id: "l1".to_owned(),
        url: URL.to_owned(),
        outcome: Outcome::Opened,
    };
    assert_eq!(app.note().await, expected);
    server.list(&["l1"]);
    app.tells_nothing().await;
    assert_eq!(app.opened(), [URL]);
    assert_eq!(server.acks(1).await, ["opened"]);
}

#[tokio::test]
async fn a_link_that_waited_before_the_app_came_is_opened() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    server.add("l1", URL);
    server.list(&["l1"]);
    assert_eq!(app.note().await.outcome, Outcome::Opened);
}

#[tokio::test]
async fn a_link_that_another_viewer_took_is_left_alone() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    server.add("l1", URL);
    server.queue().links[0]["status"] = "claimed".into();
    server.announce("l1");
    app.tells_nothing().await;
    assert_eq!(app.opened(), Vec::<String>::new());
    assert_eq!(server.queue().acks, Vec::<String>::new());
}

#[tokio::test]
async fn an_address_that_is_not_the_webs_is_never_opened() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    for (id, url) in [("l1", "javascript:alert(1)"), ("l2", "file:///etc/passwd")] {
        server.add(id, url);
        server.announce(id);
        assert_eq!(app.note().await.outcome, Outcome::Refused);
    }
    assert_eq!(app.opened(), Vec::<String>::new());
    assert_eq!(server.acks(2).await, ["blocked", "blocked"]);
}

#[tokio::test]
async fn by_default_only_the_sessions_in_a_pane_get_their_links_opened() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::default()).await;
    server.add("l1", URL);
    server.list(&["l1"]);
    app.tells_nothing().await;
    assert_eq!(server.queue().lists, 0);
    app.links.show(vec![session()]);
    assert_eq!(app.note().await.outcome, Outcome::Opened);
}

#[tokio::test]
async fn a_change_of_the_setting_counts_at_once() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::Panes).await;
    server.add("l1", URL);
    server.list(&["l1"]);
    app.tells_nothing().await;
    app.links.claim_for(ClaimFor::All);
    assert_eq!(app.note().await.outcome, Outcome::Opened);
}

#[tokio::test]
async fn no_session_gets_its_links_opened_when_the_user_wants_none() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::None).await;
    app.links.show(vec![session()]);
    server.add("l1", URL);
    server.announce("l1");
    app.tells_nothing().await;
    assert_eq!(server.queue().lists, 0);
}

#[tokio::test]
async fn a_window_in_use_opens_a_link_at_once() {
    let server = Server::start().await;
    let mut app = App::with_window(&server, ClaimFor::All, true).await;
    server.add("l1", URL);
    server.announce("l1");
    let note = timeout(HEAD_START / 2, app.note()).await.unwrap();
    assert_eq!(note.outcome, Outcome::Opened);
}

#[tokio::test]
async fn a_window_that_is_not_in_use_leaves_a_link_to_a_dashboard_that_is() {
    let server = Server::start().await;
    let mut app = App::with_window(&server, ClaimFor::All, false).await;
    server.add("l1", URL);
    server.add("l2", URL);
    server.announce("l1");
    server.announce("l2");
    app.tells_nothing().await;
    server.queue().links[0]["status"] = "opened".into();
    assert_eq!(app.note().await.id, "l2");
    app.tells_nothing().await;
    assert_eq!(app.opened(), [URL]);
}

#[tokio::test]
async fn a_link_that_did_not_open_can_be_opened_again() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    *app.browser.fails.lock().unwrap() = true;
    server.add("l1", URL);
    server.announce("l1");
    let reason = "The browser didn't start: no browser".to_owned();
    assert_eq!(app.note().await.outcome, Outcome::Failed { reason });
    assert_eq!(server.acks(1).await, ["blocked"]);
    *app.browser.fails.lock().unwrap() = false;
    let again = app.links.open_again(&session(), "l1").await.unwrap();
    assert_eq!(again.map(|note| note.outcome), Some(Outcome::Opened));
    assert_eq!(server.acks(2).await, ["blocked", "opened"]);
    let third = app.links.open_again(&session(), "l1").await;
    assert_eq!(third, Ok(None));
    assert_eq!(app.opened().len(), 2);
}

#[tokio::test]
async fn an_answer_that_got_lost_is_sent_again_and_opens_nothing_twice() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    server.queue().failing = vec!["ack", "ack"];
    server.add("l1", URL);
    server.announce("l1");
    assert_eq!(app.note().await.outcome, Outcome::Opened);
    assert_eq!(server.acks(1).await, ["opened"]);
    assert_eq!(app.opened(), [URL]);
}

#[tokio::test]
async fn a_list_that_failed_is_asked_for_again() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    server.queue().failing = vec!["links"];
    server.add("l1", URL);
    server.list(&["l1"]);
    assert_eq!(app.note().await.outcome, Outcome::Opened);
}

#[tokio::test]
async fn a_claim_without_an_answer_says_so_with_the_address() {
    let server = Server::start().await;
    let mut app = App::start(&server, ClaimFor::All).await;
    server.queue().failing = vec!["claim"];
    server.add("l1", URL);
    server.announce("l1");
    let note = app.note().await;
    assert!(matches!(note.outcome, Outcome::Failed { .. }));
    assert_eq!(note.url, URL);
    assert_eq!(app.opened(), Vec::<String>::new());
}
