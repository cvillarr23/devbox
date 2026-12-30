//! The socket with a real client, in a folder of its own.

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use devbox_desktop_cli::protocol::{Code, Failure, Gateway, METHODS, Session};
use serde_json::{Value, json};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::net::UnixStream;
use tokio::task::JoinHandle;
use uuid::Uuid;

use super::methods::Shown;
use super::server::{MAX_CONNECTIONS, Server};
use super::*;

/// Two gateways, and one session on the first.
struct Fixed;

impl Catalog for Fixed {
    fn gateways(&self) -> Vec<Gateway> {
        let named = |id: &str| Gateway {
            id: id.to_owned(),
            label: "home".to_owned(),
            status: "connected".to_owned(),
            version: None,
        };
        vec![named("g1"), named("g2")]
    }

    fn sessions(&self) -> Vec<Session> {
        vec![Session {
            gateway: "g1".to_owned(),
            uid: "u1".to_owned(),
            name: "api".to_owned(),
            title: String::new(),
            state: "idle".to_owned(),
            level: None,
            reason: None,
            branch: String::new(),
            prs: Vec::new(),
            prompts: Vec::new(),
            stale: false,
        }]
    }
}

/// Keeps the notices, or refuses them for a reason.
#[derive(Default)]
pub struct Notices {
    shown: Mutex<Vec<(String, String)>>,
    refuses: Option<&'static str>,
}

impl Notifier for Notices {
    fn show(&self, title: String, body: String) -> Shown<'_> {
        Box::pin(async move {
            self.shown.lock().unwrap().push((title, body));
            self.refuses.map_or(Ok(()), |reason| Err(reason.to_owned()))
        })
    }
}

/// A window that answers with the call it got, but for the session `gone`.
#[derive(Default)]
struct Echo {
    raised: AtomicUsize,
}

impl Window for Echo {
    fn ask(&self, call: &Call) -> Replied {
        let call = json!(call);
        Box::pin(async move {
            match call["params"]["uid"] == "gone" {
                true => Err(Failure::new(Code::NotFound, "No")),
                false => Ok(call),
            }
        })
    }

    fn raise(&self) {
        self.raised.fetch_add(1, Ordering::Relaxed);
    }
}

/// A running socket, which goes away with its folder.
pub struct Socket {
    folder: PathBuf,
    window: Arc<Echo>,
    task: JoinHandle<()>,
}

impl Socket {
    pub fn open(catalog: impl Catalog + 'static) -> Self {
        Self::with(catalog, Arc::default())
    }

    fn with(catalog: impl Catalog + 'static, notices: Arc<Notices>) -> Self {
        // Short, because a socket's path has room for about 100 bytes.
        let name = Uuid::new_v4().simple().to_string();
        let folder = std::env::temp_dir().join(format!("dbx-{}", &name[..12]));
        let server = Server::open(&folder.join("control.sock")).unwrap();
        let window = Arc::new(Echo::default());
        let methods = Methods::new(Arc::new(catalog), notices, window.clone());
        let task = tokio::spawn(server.run(Arc::new(methods)));
        Self {
            folder,
            window,
            task,
        }
    }

    fn path(&self) -> PathBuf {
        self.folder.join("control.sock")
    }

    pub async fn connect(&self) -> Client {
        let stream = UnixStream::connect(self.path()).await.unwrap();
        Client(BufReader::new(stream))
    }
}

impl Drop for Socket {
    fn drop(&mut self) {
        self.task.abort();
        let _ = fs::remove_dir_all(&self.folder);
    }
}

pub struct Client(BufReader<UnixStream>);

impl Client {
    async fn send(&mut self, line: &str) {
        let line = format!("{line}\n");
        self.0.get_mut().write_all(line.as_bytes()).await.unwrap();
    }

    async fn read(&mut self) -> Value {
        let mut line = String::new();
        self.0.read_line(&mut line).await.unwrap();
        serde_json::from_str(&line).unwrap()
    }

    pub async fn ask(&mut self, method: &str, params: Value) -> Value {
        let request = json!({"id": method, "method": method, "params": params});
        self.send(&request.to_string()).await;
        let answer = self.read().await;
        assert_eq!(answer["id"], method);
        answer
    }
}

fn mode(path: &std::path::Path) -> u32 {
    fs::metadata(path).unwrap().permissions().mode() & 0o777
}

#[tokio::test]
async fn only_the_user_can_reach_the_socket() {
    let socket = Socket::open(Fixed);
    assert_eq!(mode(&socket.folder), 0o700);
    assert_eq!(mode(&socket.path()), 0o600);
    assert_eq!(mode(&socket.folder.join("control.lock")), 0o600);
}

#[tokio::test]
async fn a_folder_that_others_could_enter_is_closed() {
    let socket = Socket::open(Fixed);
    socket.task.abort();
    let folder = socket.folder.join("open");
    fs::create_dir(&folder).unwrap();
    fs::set_permissions(&folder, fs::Permissions::from_mode(0o755)).unwrap();
    let _server = Server::open(&folder.join("control.sock")).unwrap();
    assert_eq!(mode(&folder), 0o700);
}

#[tokio::test]
async fn the_system_methods_name_the_version_and_every_method() {
    let socket = Socket::open(Fixed);
    let mut client = socket.connect().await;
    let answer = client.ask("system.ping", Value::Null).await;
    assert_eq!(answer["ok"], true);
    assert_eq!(answer["result"]["protocol"], 1);
    let answer = client.ask("system.capabilities", json!({})).await;
    assert_eq!(answer["result"]["methods"], json!(METHODS));
}

#[tokio::test]
async fn an_unknown_method_and_a_broken_line_are_refused_and_the_next_request_works() {
    let socket = Socket::open(Fixed);
    let mut client = socket.connect().await;
    let answer = client.ask("prompt.answer", json!({"text": "yes"})).await;
    assert_eq!(answer["ok"], false);
    assert_eq!(answer["error"]["code"], "unknown-method");
    for line in ["{", "[]", r#"{"id": 1}"#, "\u{1}"] {
        client.send(line).await;
        let answer = client.read().await;
        assert_eq!(answer["error"]["code"], "bad-request", "{line}");
    }
    client.send("  ").await;
    let answer = client.ask("system.ping", Value::Null).await;
    assert_eq!(answer["ok"], true);
}

#[tokio::test]
async fn a_line_without_an_end_is_refused_and_the_socket_goes_on() {
    let socket = Socket::open(Fixed);
    let mut client = socket.connect().await;
    let long = "x".repeat(devbox_desktop_cli::protocol::MAX_LINE + 1);
    client.0.get_mut().write_all(long.as_bytes()).await.unwrap();
    assert_eq!(client.read().await["error"]["code"], "bad-request");
    let mut line = String::new();
    assert_eq!(client.0.read_line(&mut line).await.unwrap(), 0);
    let answer = socket.connect().await.ask("system.ping", Value::Null).await;
    assert_eq!(answer["ok"], true);
}

#[tokio::test]
async fn one_connection_too_many_is_told_so() {
    let socket = Socket::open(Fixed);
    let mut open = Vec::new();
    for _ in 0..MAX_CONNECTIONS {
        let mut client = socket.connect().await;
        client.ask("system.ping", Value::Null).await;
        open.push(client);
    }
    let mut late = socket.connect().await;
    assert_eq!(late.read().await["error"]["code"], "busy");
}

#[tokio::test]
async fn a_second_app_leaves_the_socket_alone_and_a_later_one_takes_a_left_one() {
    let socket = Socket::open(Fixed);
    let second = Server::open(&socket.path()).err().unwrap();
    assert!(second.contains("another"), "{second}");
    let answer = socket.connect().await.ask("system.ping", Value::Null).await;
    assert_eq!(answer["ok"], true);

    let left = socket.folder.join("left.sock");
    drop(std::os::unix::net::UnixListener::bind(&left).unwrap());
    assert!(UnixStream::connect(&left).await.is_err());
    let server = Server::open(&left).unwrap();
    assert!(UnixStream::connect(&left).await.is_ok());
    drop(server);
}

#[tokio::test]
async fn sessions_can_be_asked_of_one_gateway() {
    let socket = Socket::open(Fixed);
    let mut client = socket.connect().await;
    let all = client.ask("session.list", Value::Null).await;
    assert_eq!(all["result"]["sessions"][0]["uid"], "u1");
    let none = client.ask("session.list", json!({"gateway": "g2"})).await;
    assert_eq!(none["result"]["sessions"], json!([]));
    let unknown = client.ask("session.list", json!({"gateway": "g3"})).await;
    assert_eq!(unknown["error"]["code"], "not-found");
}

#[tokio::test]
async fn a_notice_says_that_a_script_sent_it() {
    let notices = Arc::new(Notices::default());
    let socket = Socket::with(Fixed, notices.clone());
    let mut client = socket.connect().await;
    let answer = client.ask("notify", json!({"title": "Built"})).await;
    assert_eq!(answer["result"], json!({"shown": true}));
    let params = json!({"title": "Built", "body": "In 3 min"});
    client.ask("notify", params).await;
    let shown = notices.shown.lock().unwrap().clone();
    assert_eq!(shown[0].1, "Sent by a script");
    assert_eq!(shown[1].1, "In 3 min\nSent by a script");
}

#[tokio::test]
async fn a_notice_that_is_not_shown_says_why() {
    let notices = Notices {
        refuses: Some("quiet hours"),
        ..Notices::default()
    };
    let socket = Socket::with(Fixed, Arc::new(notices));
    let mut client = socket.connect().await;
    let answer = client.ask("notify", json!({"title": "Built"})).await;
    let result = json!({"shown": false, "reason": "quiet hours"});
    assert_eq!(answer["result"], result);
    for title in ["  ", &"x".repeat(101)] {
        let answer = client.ask("notify", json!({"title": title})).await;
        assert_eq!(answer["error"]["code"], "bad-request");
    }
}

#[tokio::test]
async fn the_page_gets_the_calls_about_panes_and_only_a_focus_raises_the_window() {
    let socket = Socket::open(Fixed);
    let mut client = socket.connect().await;
    let raised = || socket.window.raised.load(Ordering::Relaxed);
    let key = json!({"gateway": "g1", "uid": "u1"});
    let answer = client.ask("session.open", key.clone()).await;
    let params = json!({"gateway": "g1", "uid": "u1", "split": "tab", "focus": false});
    assert_eq!(answer["result"]["params"], params);
    client.ask("pane.list", json!({})).await;
    client.ask("pane.split", json!({"to": "down"})).await;
    let gone = json!({"gateway": "g1", "uid": "gone"});
    let answer = client.ask("session.focus", gone).await;
    assert_eq!(answer["error"]["code"], "not-found");
    assert_eq!(raised(), 0);
    client.ask("session.focus", key).await;
    let params = json!({"gateway": "g1", "uid": "u1", "focus": true});
    client.ask("session.open", params).await;
    assert_eq!(raised(), 2);
    let sideways = client.ask("pane.split", json!({"to": "left"})).await;
    assert_eq!(sideways["error"]["code"], "bad-request");
}
