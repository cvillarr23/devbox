//! The gateways against small servers on this machine, with a keychain in memory.

use std::collections::HashMap;
use std::fs;
use std::path::Path;
use std::sync::mpsc;

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::task::JoinSet;

use serde_json::json;

use super::connection::SignInReason;
use super::*;
use crate::attention::Key;
use crate::control::Catalog;
use crate::control::tests::Socket;
use crate::widgets_panel::{self, Panels};
use devbox_desktop_cli::protocol::METHODS;

const TOKEN: &str = "token-that-stays-secret";
const FAST: Duration = Duration::from_millis(50);
const LIMIT: Duration = Duration::from_secs(20);

/// A gateway that knows a few routes.
struct Server {
    port: u16,
    settings: Arc<Mutex<Settings>>,
    /// The requests about sessions, by method and path.
    seen: Arc<Mutex<Vec<String>>>,
    /// The JSON bodies of the POST requests about sessions and spawns.
    bodies: Arc<Mutex<Vec<serde_json::Value>>>,
    task: JoinHandle<()>,
}

struct Settings {
    token: String,
    info: &'static str,
    has_events: bool,
    spawn_warning: Option<&'static str>,
    /// What the event stream sends after the snapshot.
    then: &'static str,
    /// The status and body for an answer to a prompt.
    answered: (u16, &'static str),
}

const INFO: &str = r#"{"version": "0.32.92", "features": ["events-stream", "terminal-uid"], "user_actions": "all"}"#;
const SNAPSHOT: &str = "event: snapshot\ndata: {\"rev\": 1, \"nodes\": {\"api\": {\"name\": \"api\", \"uid\": \"u1\"}}}\n\n";

impl Server {
    async fn start() -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let settings = Arc::new(Mutex::new(Settings {
            token: TOKEN.to_owned(),
            info: INFO,
            has_events: true,
            spawn_warning: None,
            then: "",
            answered: (200, r#"{"result": "delivered"}"#),
        }));
        let seen = Arc::new(Mutex::default());
        let bodies = Arc::new(Mutex::default());
        let task = tokio::spawn(accept(
            listener,
            settings.clone(),
            seen.clone(),
            bodies.clone(),
        ));
        Self {
            port,
            settings,
            seen,
            bodies,
            task,
        }
    }

    fn set(&self, change: impl FnOnce(&mut Settings)) {
        change(&mut self.settings.lock().unwrap());
    }

    fn address(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }

    fn with_token(&self, token: &str) -> NewGateway {
        NewGateway {
            address: self.address(),
            label: String::new(),
            auth: AuthKind::Token,
            token: token.to_owned(),
        }
    }
}

/// Closes the open streams too.
impl Drop for Server {
    fn drop(&mut self) {
        self.task.abort();
    }
}

async fn accept(
    listener: TcpListener,
    settings: Arc<Mutex<Settings>>,
    seen: Arc<Mutex<Vec<String>>>,
    bodies: Arc<Mutex<Vec<serde_json::Value>>>,
) {
    let mut connections = JoinSet::new();
    while let Ok((stream, _)) = listener.accept().await {
        connections.spawn(answer(
            stream,
            settings.clone(),
            seen.clone(),
            bodies.clone(),
        ));
    }
}

/// The length in bytes of the body that the head names.
fn content_length(head: &str) -> usize {
    head.lines()
        .find_map(|line| {
            let (name, value) = line.split_once(':')?;
            name.eq_ignore_ascii_case("content-length")
                .then(|| value.trim().parse().ok())
                .flatten()
        })
        .unwrap_or(0)
}

async fn answer(
    mut stream: TcpStream,
    settings: Arc<Mutex<Settings>>,
    seen: Arc<Mutex<Vec<String>>>,
    bodies: Arc<Mutex<Vec<serde_json::Value>>>,
) {
    let mut buf = Vec::new();
    loop {
        if let Some(at) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            let head = String::from_utf8_lossy(&buf[..at + 4]);
            if buf.len() >= at + 4 + content_length(&head) {
                break;
            }
        }
        if !matches!(stream.read_buf(&mut buf).await, Ok(1..)) {
            return;
        }
    }
    let full = String::from_utf8_lossy(&buf);
    note_seen(&full, &seen, &bodies);
    let reply = reply(&full, &settings.lock().unwrap());
    let _ = stream.write_all(reply.as_bytes()).await;
    if reply.contains("text/event-stream") {
        std::future::pending::<()>().await;
    }
}

/// Keeps the method and path of each request about a session, and the body of each POST.
fn note_seen(request: &str, seen: &Mutex<Vec<String>>, bodies: &Mutex<Vec<serde_json::Value>>) {
    if let Some((line, _)) = request.split_once(" HTTP/")
        && (line.contains(" /api/sessions") || line.contains(" /api/spawn"))
    {
        seen.lock().unwrap().push(line.to_owned());
        if line.starts_with("POST ")
            && let Some((_, body)) = request.split_once("\r\n\r\n")
            && let Ok(body) = serde_json::from_str(body)
        {
            bodies.lock().unwrap().push(body);
        }
    }
}

/// What a POST body names the session, or `None`.
fn body_name(request: &str) -> String {
    request
        .split_once("\r\n\r\n")
        .and_then(|(_, body)| serde_json::from_str::<serde_json::Value>(body).ok())
        .and_then(|body| body["name"].as_str().map(str::to_owned))
        .unwrap_or_default()
}

fn reply(request: &str, settings: &Settings) -> String {
    let head = request.split("\r\n\r\n").next().unwrap_or(request);
    let path = head.split(' ').nth(1).unwrap_or_default();
    let method = head.split(' ').next().unwrap_or_default();
    let bearer = format!("authorization: bearer {}\r\n", settings.token);
    if !head.to_lowercase().contains(&bearer) {
        return body(401, "{}");
    }
    match (method, path) {
        ("GET", "/api/info") => body(200, settings.info),
        ("GET", "/api/events") if settings.has_events => {
            let then = settings.then;
            format!("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n{SNAPSHOT}{then}")
        }
        (_, path) if path.ends_with("/status/ack") => body(200, "{}"),
        ("GET", "/api/sessions") => body(200, "[]"),
        ("POST", "/api/sessions") => {
            let name = body_name(request);
            body(200, &json!({"name": name, "uid": "u-new"}).to_string())
        }
        ("POST", "/api/spawn") => {
            let name = body_name(request);
            let mut answer = json!({"name": name});
            if let Some(warning) = settings.spawn_warning {
                answer["warning"] = json!(warning);
            }
            body(200, &answer.to_string())
        }
        (_, "/api/sessions/api") if method == "DELETE" => body(204, ""),
        (_, "/api/sessions/api/reconnect") => body(200, "{}"),
        (_, "/api/sessions/api/attention") => body(409, "{}"),
        (_, "/api/sessions/api/prompts/0-1/answer") => {
            let (status, text) = settings.answered;
            body(status, text)
        }
        (_, "/api/sessions/api/input") => {
            let (status, text) = settings.answered;
            body(status, text)
        }
        ("POST", "/api/sessions/api/messages") => {
            body(200, r#"{"delivered": [{"to": "api:0", "id": 7}]}"#)
        }
        ("GET", path) if path.starts_with("/api/sessions/api/messages") => body(
            200,
            r#"{"messages": [{"id": 7, "at": 5, "kind": "update", "body": "hi", "from": {"session": "user"}}]}"#,
        ),
        (_, "/api/sessions/api/widgets/needs") => body(200, r#"{"items":[]}"#),
        ("GET", "/api/widgets") => body(200, r#"["05-needs.js"]"#),
        ("GET", "/api/settings") => body(200, r#"{"hidden": {}}"#),
        ("GET", "/api/sessions/api") => body(200, r#"{"name":"api","uid":"u1"}"#),
        ("GET", path) if path.starts_with("/api/sessions/") => {
            let name = &path["/api/sessions/".len()..];
            if name == "hidden" {
                body(500, "{}")
            } else {
                body(200, &json!({"name": name, "uid": "u-new"}).to_string())
            }
        }
        _ => body(404, "no"),
    }
}

fn body(status: u16, text: &str) -> String {
    let length = text.len();
    format!("HTTP/1.1 {status} X\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n{text}")
}

/// A keychain in memory, which can refuse or wait like the system's.
#[derive(Default)]
struct Memory {
    items: Mutex<HashMap<String, String>>,
    refuses: Mutex<bool>,
    /// Loading this gateway's token waits until the sender is gone.
    waits: Mutex<Option<(String, mpsc::Receiver<()>)>>,
}

impl Memory {
    fn check(&self) -> Result<(), String> {
        match *self.refuses.lock().unwrap() {
            true => Err("refused".to_owned()),
            false => Ok(()),
        }
    }

    fn refuse(&self, refuses: bool) {
        *self.refuses.lock().unwrap() = refuses;
    }

    fn token(&self, id: &str) -> Option<String> {
        self.items.lock().unwrap().get(id).cloned()
    }
}

impl Keychain for Memory {
    fn load(&self, id: &str) -> Result<Option<String>, String> {
        let wait = self.waits.lock().unwrap().take_if(|(slow, _)| slow == id);
        if let Some((_, wait)) = wait {
            let _ = wait.recv();
        }
        self.check()?;
        Ok(self.token(id))
    }

    fn save(&self, id: &str, token: &str) -> Result<(), String> {
        self.check()?;
        let mut items = self.items.lock().unwrap();
        items.insert(id.to_owned(), token.to_owned());
        Ok(())
    }

    fn delete(&self, id: &str) -> Result<(), String> {
        self.check()?;
        self.items.lock().unwrap().remove(id);
        Ok(())
    }
}

/// A new folder, and a keychain that outlives the app.
struct Home {
    folder: PathBuf,
    keychain: Arc<Memory>,
}

impl Home {
    fn new() -> Self {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        Self {
            folder,
            keychain: Arc::default(),
        }
    }

    fn file(&self) -> PathBuf {
        self.folder.join("gateways.toml")
    }

    /// Starts the app, or starts it again.
    fn open(&self) -> Gateways {
        Gateways::open_with(self.file(), self.keychain.clone(), FAST)
    }
}

impl Drop for Home {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.folder);
    }
}

/// Waits until the gateway's status is what the test wants.
async fn wait(gateways: &Gateways, id: &str, done: impl Fn(&Status) -> bool) {
    let mut changes = gateways.changes();
    let wait = async {
        while !gateways.status(id).is_some_and(|status| done(&status)) {
            changes.changed().await.unwrap();
        }
    };
    let waited = tokio::time::timeout(LIMIT, wait).await;
    assert!(waited.is_ok(), "stayed {:?}", gateways.status(id));
}

async fn connected(gateways: &Gateways, id: &str) {
    wait(gateways, id, |status| *status == Status::Connected).await;
}

fn is_unauthorized(status: &Status) -> bool {
    let why = SignInReason::Unauthorized;
    *status == Status::SignInAgain { why }
}

fn view_of(gateways: &Gateways, id: &str) -> View {
    let all = gateways.overview().gateways;
    all.into_iter().find(|view| view.id == id).unwrap()
}

#[tokio::test]
async fn a_gateway_connects_again_after_a_relaunch_and_its_token_is_only_in_the_keychain() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app
        .add(server.with_token(&format!(" {TOKEN}\n")))
        .await
        .unwrap();
    connected(&app, &id).await;
    assert_eq!(home.keychain.token(&id).as_deref(), Some(TOKEN));
    let shown = serde_json::to_string(&app.overview()).unwrap();
    let file = fs::read_to_string(home.file()).unwrap();
    assert!(file.contains(&id) && shown.contains(&id));
    assert!(!file.contains(TOKEN) && !shown.contains(TOKEN));
    drop(app);

    let app = home.open();
    connected(&app, &id).await;
    let view = view_of(&app, &id);
    assert_eq!(view.label, format!("127.0.0.1:{}", server.port));
    assert!(view.remembered);
}

#[tokio::test]
async fn the_sessions_and_the_client_of_a_connected_gateway_can_be_read() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    assert!(app.client(&id).is_some());
    assert!(app.client("another").is_none());
    assert_eq!(view_of(&app, &id).sessions, 1);
}

#[tokio::test]
async fn the_page_gets_the_sessions_of_every_gateway() {
    let home = Home::new();
    let (first, second) = (Server::start().await, Server::start().await);
    let app = home.open();
    let (sender, mut shown) = tokio::sync::mpsc::unbounded_channel();
    app.watch_sessions(move |sessions| sender.send(sessions).is_ok());
    let ids = [
        app.add(first.with_token(TOKEN)).await.unwrap(),
        app.add(second.with_token(TOKEN)).await.unwrap(),
    ];
    let both = async {
        loop {
            let shown = shown.recv().await.unwrap();
            if shown.len() == 2 && shown.iter().all(|g| !g.nodes.is_empty()) {
                return shown;
            }
        }
    };
    let shown = tokio::time::timeout(LIMIT, both).await.unwrap();
    for (sessions, id) in shown.iter().zip(ids) {
        assert_eq!(sessions.gateway, id);
        assert_eq!((sessions.stale, sessions.last_seen), (false, None));
        assert!(sessions.complete);
        assert!(sessions.can_act);
        let node = &sessions.nodes[0];
        assert_eq!((node.uid.as_str(), node.name.as_str()), ("u1", "api"));
    }
}

#[tokio::test]
async fn a_gateway_that_goes_away_keeps_its_sessions_and_says_when_it_was_seen() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    connected(&app, &id).await;
    let mut changes = app.changes();
    while app.sessions()[0].nodes.is_empty() {
        changes.changed().await.unwrap();
    }
    drop(server);
    wait(&app, &id, |status| status.is_stale()).await;
    let sessions = app.sessions().remove(0);
    assert!(sessions.stale);
    assert!(!sessions.complete);
    assert!(sessions.last_seen.is_some());
    assert_eq!(sessions.nodes[0].uid, "u1");
}

#[tokio::test]
async fn opening_a_session_marks_the_one_with_that_uid_as_seen() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    assert_eq!(app.ack(&id, "u1").await, Ok(()));
    assert_eq!(app.ack(&id, "gone").await, Ok(()));
    assert_eq!(
        *server.seen.lock().unwrap(),
        ["POST /api/sessions/api/status/ack"]
    );
}

#[tokio::test]
async fn the_sidebar_acts_on_the_session_that_has_the_uid() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    assert_eq!(app.reconnect_session(&id, "u1").await, Ok(()));
    assert_eq!(app.needs_of(&id, "u1").await.unwrap()["items"], json!([]));
    assert_eq!(app.session_list(&id).await.map(|all| all.len()), Ok(0));
    let dismiss = serde_json::from_value(json!({"action": "dismiss", "base_rev": 3})).unwrap();
    assert_eq!(
        app.set_attention(&id, "u1", dismiss).await,
        Err(Problem::Stale)
    );
    assert_eq!(app.end_session(&id, "u1").await, Ok(()));
    assert_eq!(app.end_session(&id, "gone").await, Err(Problem::Ended));
    assert_eq!(
        *server.seen.lock().unwrap(),
        [
            "POST /api/sessions/api/reconnect",
            "GET /api/sessions/api/widgets/needs",
            "GET /api/sessions",
            "POST /api/sessions/api/attention",
            "DELETE /api/sessions/api",
        ]
    );
}

#[tokio::test]
async fn an_answer_goes_to_the_session_with_the_uid_and_the_page_gets_what_the_gateway_said() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    let yes = || serde_json::from_value(json!({"choice": "yes"})).unwrap();
    for (status, text, data) in [
        (200, r#"{"result": "delivered"}"#, json!({})),
        (
            409,
            r#"{"error": "stale", "prompt": {"id": "0-2"}, "reason": "prompt changed"}"#,
            json!({"error": "stale", "prompt": {"id": "0-2"}, "reason": "prompt changed"}),
        ),
        (
            423,
            r#"{"error": "busy", "reason": "user typing"}"#,
            json!({"reason": "user typing"}),
        ),
        (501, r#"{"error": "too old"}"#, json!({"error": "too old"})),
        (
            503,
            r#"{"error": "target offline"}"#,
            json!({"error": "target offline"}),
        ),
        (
            503,
            r#"{"error": "no such pane", "typed": ["1"]}"#,
            json!({"error": "no such pane", "typed": ["1"]}),
        ),
    ] {
        server.set(|settings| settings.answered = (status, text));
        let answered = app.answer_prompt(&id, "u1", "0-1", yes()).await.unwrap();
        assert_eq!(
            serde_json::to_value(answered).unwrap(),
            json!({"status": status, "data": data})
        );
    }
    server.set(|settings| settings.answered = (403, r#"{"error": "sign in"}"#));
    let refused = app.answer_prompt(&id, "u1", "0-1", yes()).await;
    assert!(matches!(refused, Err(Problem::Gateway { .. })));
    let ended = app.answer_prompt(&id, "gone", "0-1", yes()).await;
    assert_eq!(ended, Err(Problem::Ended));
    assert_eq!(server.bodies.lock().unwrap()[0], json!({"choice": "yes"}));
}

/// Waits until the gateway's session `uid` is known.
async fn knows(app: &Gateways, id: &str, uid: &str) {
    let mut changes = app.changes();
    while app.with_state(id, |s| s.get(uid).is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
}

#[tokio::test]
async fn messages_and_input_go_to_the_session_that_has_the_uid() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    knows(&app, &id, "u1").await;
    let message = |to: &str| {
        let body = json!({"to": to, "kind": "update", "body": "hi"});
        serde_json::from_value(body).unwrap()
    };

    let own = app.messages_of(&id, "u1", None).await.unwrap();
    assert_eq!((own[0].id, own[0].from.session.as_str()), (Some(7), "user"));
    app.messages_of(&id, "u1", Some("u1")).await.unwrap();
    app.send_message(&id, "u1", None, message("children"))
        .await
        .unwrap();
    app.send_message(&id, "u1", Some("u1"), message("pm"))
        .await
        .unwrap();
    app.type_into_agent(&id, "u1", "go on").await.unwrap();
    assert_eq!(
        *server.seen.lock().unwrap(),
        [
            "GET /api/sessions/api/messages?with=user",
            "GET /api/sessions/api/messages?with=api",
            "POST /api/sessions/api/messages",
            "POST /api/sessions/api/messages",
            "POST /api/sessions/api/input",
        ]
    );
    assert_eq!(
        *server.bodies.lock().unwrap(),
        [
            json!({"to": "children", "kind": "update", "body": "hi"}),
            json!({"to": "api", "kind": "update", "body": "hi"}),
            json!({"text": "go on"}),
        ]
    );
}

#[tokio::test]
async fn a_message_about_a_child_that_ended_is_sent_to_nobody() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    knows(&app, &id, "u1").await;
    let message = serde_json::from_value(json!({"kind": "update", "body": "hi"})).unwrap();
    let sent = app.send_message(&id, "u1", Some("gone"), message).await;
    assert_eq!(sent, Err(Problem::Ended));
    let read = app.messages_of(&id, "u1", Some("gone")).await;
    assert_eq!(read, Err(Problem::Ended));
    assert!(server.seen.lock().unwrap().is_empty());
}

#[tokio::test]
async fn input_for_a_busy_agent_says_what_the_gateway_said() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    knows(&app, &id, "u1").await;
    let stale = r#"{"error": "stale", "reason": "agent is not idle"}"#;
    server.set(|settings| settings.answered = (409, stale));
    let answered = app.type_into_agent(&id, "u1", "go on").await.unwrap();
    assert_eq!(
        serde_json::to_value(answered).unwrap(),
        json!({"status": 409, "data": {"error": "stale", "reason": "agent is not idle"}})
    );
}

#[tokio::test]
async fn a_wrong_token_adds_nothing() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let added = app.add(server.with_token("wrong")).await;
    assert_eq!(added, Err(Problem::Unauthorized));
    assert!(app.overview().gateways.is_empty());
    assert!(home.keychain.items.lock().unwrap().is_empty());
    assert!(!home.file().exists());
}

#[tokio::test]
async fn the_same_address_is_refused() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    app.add(server.with_token(TOKEN)).await.unwrap();
    let again = app.add(server.with_token(TOKEN)).await;
    assert!(matches!(again, Err(Problem::AlreadyAdded { .. })));
    assert_eq!(home.keychain.items.lock().unwrap().len(), 1);
}

#[tokio::test]
async fn a_changed_token_is_noticed_on_that_gateway_only_and_a_new_one_needs_no_restart() {
    let home = Home::new();
    let (first, second) = (Server::start().await, Server::start().await);
    let app = home.open();
    let changed = app.add(first.with_token(TOKEN)).await.unwrap();
    let other = app.add(second.with_token(TOKEN)).await.unwrap();
    connected(&app, &changed).await;
    connected(&app, &other).await;

    // The open stream stays, as on a real gateway.
    first.set(|settings| settings.token = "a-new-token".to_owned());
    wait(&app, &changed, is_unauthorized).await;
    assert!(app.client(&changed).is_none());
    assert_eq!(app.status(&other), Some(Status::Connected));

    let wrong = app.sign_in(&changed, "wrong").await;
    assert_eq!(wrong, Err(Problem::Unauthorized));
    app.sign_in(&changed, "a-new-token").await.unwrap();
    connected(&app, &changed).await;
    let token = home.keychain.token(&changed);
    assert_eq!(token.as_deref(), Some("a-new-token"));
}

#[tokio::test]
async fn a_gateway_that_stops_leaves_the_other_connected() {
    let home = Home::new();
    let (first, second) = (Server::start().await, Server::start().await);
    let app = home.open();
    let stopped = app.add(first.with_token(TOKEN)).await.unwrap();
    let other = app.add(second.with_token(TOKEN)).await.unwrap();
    connected(&app, &stopped).await;
    connected(&app, &other).await;
    drop(first);
    wait(&app, &stopped, |s| matches!(s, Status::Offline { .. })).await;
    assert_eq!(app.status(&other), Some(Status::Connected));
}

#[tokio::test]
async fn removing_a_gateway_deletes_its_token() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    app.remove(&id).await.unwrap();
    assert_eq!(home.keychain.token(&id), None);
    assert!(app.overview().gateways.is_empty());
    assert!(home.open().overview().gateways.is_empty());
    assert_eq!(app.remove(&id).await, Err(Problem::Removed));
}

#[tokio::test]
async fn a_token_that_the_keychain_keeps_is_reported_and_the_gateway_is_gone() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    home.keychain.refuse(true);
    let removed = app.remove(&id).await;
    assert!(matches!(removed, Err(Problem::TokenLeft { .. })));
    assert!(app.overview().gateways.is_empty());
}

#[tokio::test]
async fn without_a_keychain_the_token_lasts_for_this_run() {
    let (home, server) = (Home::new(), Server::start().await);
    home.keychain.refuse(true);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    connected(&app, &id).await;
    assert!(!view_of(&app, &id).remembered);
    assert!(!fs::read_to_string(home.file()).unwrap().contains(TOKEN));
    drop(app);

    let app = home.open();
    let refused = |status: &Status| {
        let why = SignInReason::Keychain {
            reason: "refused".to_owned(),
        };
        *status == Status::SignInAgain { why }
    };
    wait(&app, &id, refused).await;
}

#[tokio::test]
async fn an_open_question_of_the_keychain_holds_up_only_its_gateway() {
    let home = Home::new();
    let (first, second) = (Server::start().await, Server::start().await);
    let app = home.open();
    let waiting = app.add(first.with_token(TOKEN)).await.unwrap();
    let other = app.add(second.with_token(TOKEN)).await.unwrap();
    drop(app);

    let (answer, question) = mpsc::channel();
    *home.keychain.waits.lock().unwrap() = Some((waiting.clone(), question));
    let app = home.open();
    connected(&app, &other).await;
    assert_eq!(app.status(&waiting), Some(Status::OpeningKeychain));
    drop(answer);
    connected(&app, &waiting).await;
}

#[tokio::test]
async fn an_old_gateway_connects_once_it_is_updated() {
    let (home, server) = (Home::new(), Server::start().await);
    server.set(|settings| settings.has_events = false);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    wait(&app, &id, |s| matches!(s, Status::TooOld { .. })).await;
    server.set(|settings| settings.has_events = true);
    connected(&app, &id).await;
}

#[tokio::test]
async fn the_page_hears_what_a_gateway_can_not_do() {
    let (home, server) = (Home::new(), Server::start().await);
    server.set(|settings| {
        settings.info = r#"{"version": "0.32.50", "features": ["events-stream"], "user_actions": "access-only"}"#;
    });
    let app = home.open();
    let (sender, mut shown) = tokio::sync::mpsc::unbounded_channel();
    app.watch(move |overview| sender.send(overview).is_ok());
    assert!(shown.recv().await.unwrap().gateways.is_empty());
    app.add(server.with_token(TOKEN)).await.unwrap();
    let read = async {
        loop {
            let overview = shown.recv().await.unwrap();
            let view = &overview.gateways[0];
            if view.version.is_some() {
                return (view.can_act, view.needs_update);
            }
        }
    };
    let read = tokio::time::timeout(LIMIT, read).await;
    assert_eq!(read, Ok((false, Some("0.32.89"))));
    let sessions = &app.sessions()[0];
    assert!(!sessions.can_act && !sessions.browser && !sessions.ports);
}

#[tokio::test]
async fn the_page_hears_which_gateway_has_a_browser_and_can_show_ports_in_it() {
    let (home, server) = (Home::new(), Server::start().await);
    server.set(|settings| {
        settings.info = r#"{"version": "0.33.0", "features": ["events-stream", "terminal-uid", "browser", "ports"]}"#;
    });
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    let told = async {
        while !(app.sessions()[0].browser && app.sessions()[0].ports) {
            changes.changed().await.unwrap();
        }
    };
    tokio::time::timeout(LIMIT, told).await.unwrap();
    assert!(app.status(&id).is_some_and(|status| !status.is_stale()));
}

#[tokio::test]
async fn a_file_that_can_not_be_read_is_reported_and_kept() {
    let (home, server) = (Home::new(), Server::start().await);
    let broken = "[[gateway]]\nid = ";
    fs::write(home.file(), broken).unwrap();
    let app = home.open();
    assert!(matches!(app.overview().problem, Some(Problem::File { .. })));
    let added = app.add(server.with_token(TOKEN)).await;
    assert!(matches!(added, Err(Problem::File { .. })));
    assert_eq!(fs::read_to_string(home.file()).unwrap(), broken);
}

#[tokio::test]
async fn a_file_that_can_not_be_written_leaves_no_token() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    fs::create_dir(home.file()).unwrap();
    let added = app.add(server.with_token(TOKEN)).await;
    assert!(matches!(added, Err(Problem::File { .. })));
    assert!(home.keychain.items.lock().unwrap().is_empty());
    assert!(app.overview().gateways.is_empty());
}

#[test]
fn the_file_gives_back_what_was_written() {
    let home = Home::new();
    assert_eq!(file::read(&home.file()), Ok(Vec::new()));
    let gateway = |id: &str, auth| Saved {
        id: id.to_owned(),
        label: "Work \"1\"".to_owned(),
        base_url: Url::parse("https://devbox.example.com").unwrap(),
        auth,
    };
    let all = [gateway("a", AuthKind::Token), gateway("b", AuthKind::Proxy)];
    // Also into a folder that isn't there yet, as on the first run.
    let path: &Path = &home.folder.join("new/gateways.toml");
    file::write(path, &all).unwrap();
    assert_eq!(file::read(path), Ok(all.to_vec()));
}

fn start(name: &str) -> super::start::StartRequest {
    start_with_prompt(name, None)
}

fn start_with_prompt(name: &str, prompt: Option<&str>) -> super::start::StartRequest {
    let mut value = json!({
        "name": name,
        "environment": "local",
        "agent": "claude",
        "provider": "plan",
    });
    if let Some(prompt) = prompt {
        value["prompt"] = json!(prompt);
    }
    serde_json::from_value(value).unwrap()
}

#[tokio::test]
async fn starting_a_session_creates_and_spawns_on_the_right_paths() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    let created =
        serde_json::to_value(app.session_create(&id, start("fresh")).await.unwrap()).unwrap();
    assert_eq!(created, json!({"gateway": id, "uid": "u-new"}));
    let spawned =
        serde_json::to_value(app.session_spawn(&id, None, start("agent")).await.unwrap()).unwrap();
    assert_eq!(
        spawned,
        json!({"gateway": id, "uid": "u-new", "warning": null})
    );
    assert_eq!(
        *server.seen.lock().unwrap(),
        [
            "POST /api/sessions",
            "POST /api/spawn",
            "GET /api/sessions/agent",
        ]
    );
    assert!(matches!(
        app.session_create("missing", start("fresh")).await,
        Err(Problem::Removed)
    ));
}

#[tokio::test]
async fn a_spawn_prompt_reaches_the_gateway() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    app.session_spawn(&id, None, start_with_prompt("agent", Some("fix the tests")))
        .await
        .unwrap();
    assert_eq!(server.bodies.lock().unwrap()[0]["prompt"], "fix the tests");
    let blank = app
        .session_spawn(&id, None, start_with_prompt("blank", Some("   ")))
        .await
        .unwrap();
    assert!(serde_json::to_value(blank).is_ok());
    assert!(server.bodies.lock().unwrap()[1].get("prompt").is_none());
}

#[tokio::test]
async fn a_child_is_sent_the_parents_present_name_and_an_ended_parent_starts_nothing() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    let spawned = app
        .session_spawn(&id, Some("u1"), start("kid"))
        .await
        .unwrap();
    assert_eq!(serde_json::to_value(spawned).unwrap()["uid"], "u-new");
    assert_eq!(server.bodies.lock().unwrap()[0]["parent"], "api");
    let before = server.seen.lock().unwrap().len();
    assert!(matches!(
        app.session_spawn(&id, Some("gone"), start("kid")).await,
        Err(Problem::Ended)
    ));
    assert_eq!(server.seen.lock().unwrap().len(), before);
}

#[tokio::test]
async fn a_failed_uid_read_after_a_spawn_is_not_an_error() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    connected(&app, &id).await;
    server.set(|settings| settings.spawn_warning = Some("The spending limit is close."));
    let spawned =
        serde_json::to_value(app.session_spawn(&id, None, start("hidden")).await.unwrap()).unwrap();
    assert_eq!(
        spawned,
        json!({"gateway": id, "uid": null, "warning": "The spending limit is close."})
    );
}

#[tokio::test]
async fn an_attention_event_names_its_session_by_uid() {
    let server = Server::start().await;
    server.set(|settings| {
        settings.then = "event: attention\ndata: {\"session\": \"api\", \"level\": \"needs\"}\n\n";
    });
    let home = Home::new();
    let gateways = home.open();
    let mut entered = gateways.entered();
    let id = gateways.add(server.with_token(TOKEN)).await.unwrap();
    let key = tokio::time::timeout(LIMIT, entered.recv())
        .await
        .unwrap()
        .unwrap();
    let expected = Key {
        gateway: id,
        uid: "u1".to_owned(),
    };
    assert_eq!(key, expected);
}

/// The session of `SNAPSHOT` with a prompt that has an answer route.
const ASKS: &str = "event: snapshot\ndata: {\"rev\": 2, \"nodes\": {\"api\": {\"name\": \"api\", \"uid\": \"u1\", \"state\": \"waiting\", \"prompts\": [{\"id\": \"0-1\", \"type\": \"input\", \"agent\": \"claude\", \"context\": \"a private plan\"}]}}}\n\n";

/// Whether it is a request that acts as the user.
fn acts(request: &str) -> bool {
    !request.starts_with("GET ") || request.contains("/messages")
}

#[tokio::test]
async fn a_script_on_the_control_socket_can_read_and_never_act_as_the_user() {
    let (home, server) = (Home::new(), Server::start().await);
    server.set(|settings| settings.then = ASKS);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while Catalog::sessions(&app).iter().all(|s| s.prompts.is_empty()) {
        changes.changed().await.unwrap();
    }
    let socket = Socket::open(app.clone());
    let mut script = socket.connect().await;

    let params = json!({
        "gateway": id, "uid": "u1", "name": "api", "prompt_id": "0-1", "id": "0-1",
        "text": "yes", "title": "yes", "body": "yes", "to": "right", "pane": "p1",
    });
    let refused = [
        "prompt.answer",
        "session.answer",
        "agent.input",
        "session.input",
        "message.send",
        "session.message",
        "session.ack",
        "session.end",
    ];
    for method in METHODS.iter().chain(&refused) {
        for params in [params.clone(), json!({}), json!({"title": "yes"})] {
            script.ask(method, params).await;
        }
    }
    for method in refused {
        let answer = script.ask(method, params.clone()).await;
        assert_eq!(answer["error"]["code"], "unknown-method", "{method}");
    }

    let listed = script.ask("session.list", json!({"gateway": id})).await;
    let prompt = &listed["result"]["sessions"][0]["prompts"][0];
    assert_eq!(
        (&prompt["id"], &prompt["type"]),
        (&json!("0-1"), &json!("input"))
    );
    let gateways = script.ask("gateway.list", json!({})).await;
    assert_eq!(gateways["result"]["gateways"][0]["status"], "connected");
    for private in ["a private plan", TOKEN, "127.0.0.1/"] {
        assert!(
            !format!("{listed}{gateways}").contains(private),
            "{private}"
        );
    }

    // The route works, so the list below would show such a request.
    let seen = || server.seen.lock().unwrap().clone();
    assert_eq!(
        seen().into_iter().filter(|r| acts(r)).collect::<Vec<_>>(),
        [""; 0]
    );
    app.type_into_agent(&id, "u1", "yes").await.unwrap();
    assert!(seen().iter().any(|r| acts(r)));
}

/// The page names a panel, never a gateway or a session, and only the routes of a panel pass.
#[tokio::test]
async fn a_panel_reaches_only_the_listed_routes_of_its_own_session() {
    let (home, server) = (Home::new(), Server::start().await);
    let app = home.open();
    let id = app.add(server.with_token(TOKEN)).await.unwrap();
    let mut changes = app.changes();
    while app.with_state(&id, |s| s.get("u1").is_none()).unwrap() {
        changes.changed().await.unwrap();
    }
    let panels = Panels::default();
    let session = Key {
        gateway: id,
        uid: "u1".to_owned(),
    };
    let opened = widgets_panel::open(&app, &panels, session).await.unwrap();
    server.seen.lock().unwrap().clear();
    let panel = opened.panel;
    let ask =
        |panel, method, path| widgets_panel::forward(&app, &panels, panel, method, path, None);

    let answer = ask(panel, "GET", "/widgets/needs").await.unwrap();
    assert_eq!(answer.status, 200);
    for path in ["/../other/notes", "/api/sessions/other/notes", "/input"] {
        let refused = ask(panel, "GET", path).await;
        assert!(matches!(refused, Err(Problem::Invalid { .. })), "{path}");
    }
    let unknown = ask(panel + 1, "GET", "/notes").await;
    assert!(matches!(unknown, Err(Problem::Invalid { .. })));
    let seen = server.seen.lock().unwrap().clone();
    assert_eq!(seen, ["GET /api/sessions/api/widgets/needs"]);
}
