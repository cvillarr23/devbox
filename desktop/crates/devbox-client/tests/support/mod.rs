//! Starts a real gateway in a folder of its own, with nothing taken from the machine, and removes every
//! trace of it, also when a test fails.

use std::fs::{self, DirBuilder, File};
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Duration, Instant};

use devbox_client::{Auth, Error, Gateway, NewSession, Secret, Session};
use serde_json::Value;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use url::Url;

const START_TIMEOUT: Duration = Duration::from_secs(30);
const STOP_TIMEOUT: Duration = Duration::from_secs(15);

/// Held while a gateway starts a session's terminal. Every gateway on the machine takes the first free port
/// of the same range, so two tests that create a session at once can pick the same one. The gateway that
/// loses it tries the next, but reports a failed start when the winner's session has already ended.
static CREATING: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

pub struct TestGateway {
    dir: PathBuf,
    port: u16,
    process: Child,
    /// The names of the sessions this test created, the only ones that the cleanup may end.
    created: Mutex<Vec<String>>,
}

impl TestGateway {
    pub async fn start() -> Self {
        check_tools();
        let dir = new_dir();
        let port = free_port();
        let gateway = Self {
            process: launch(&dir, port),
            dir,
            port,
            created: Mutex::default(),
        };
        gateway.wait_until_ready().await;
        gateway
    }

    /// Stops the gateway. The sessions stay, as they do when a gateway restarts.
    pub fn stop(&mut self) {
        stop(&mut self.process);
    }

    /// Starts it again after [`Self::stop`], at the same address.
    pub async fn start_again(&mut self) {
        self.process = launch(&self.dir, self.port);
        self.wait_until_ready().await;
    }

    /// The JSON of a route, without this crate's models.
    pub async fn raw(&self, path: &str) -> Value {
        let token = fs::read_to_string(self.dir.join("state/access-token")).unwrap();
        let mut stream = TcpStream::connect(("127.0.0.1", self.port)).await.unwrap();
        let request = format!(
            "GET {path} HTTP/1.0\r\nAuthorization: Bearer {}\r\n\r\n",
            token.trim()
        );
        stream.write_all(request.as_bytes()).await.unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).await.unwrap();
        serde_json::from_str(answer.split_once("\r\n\r\n").unwrap().1).unwrap()
    }

    /// A client with the right token.
    pub fn client(&self) -> Gateway {
        let token = fs::read_to_string(self.dir.join("state/access-token")).unwrap();
        self.client_with(token.trim())
    }

    pub fn url(&self) -> Url {
        Url::parse(&format!("http://127.0.0.1:{}", self.port)).unwrap()
    }

    pub fn client_with(&self, token: &str) -> Gateway {
        Gateway::new(self.url(), Auth::Token(Secret::new(token)), "0.1.0").unwrap()
    }

    pub async fn create(&self, name: &str) -> Session {
        self.created.lock().unwrap().push(name.to_owned());
        let session = NewSession {
            name: name.to_owned(),
            ..NewSession::default()
        };
        let _one_at_a_time = CREATING.lock().await;
        self.client().create(&session).await.unwrap()
    }

    async fn wait_until_ready(&self) {
        let client = self.client_with("not-needed");
        let deadline = Instant::now() + START_TIMEOUT;
        while client.healthz().await.is_err() {
            assert!(
                Instant::now() < deadline,
                "the gateway did not start:\n{}",
                fs::read_to_string(self.dir.join("gateway.log")).unwrap_or_default()
            );
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    }

    /// Waits until the gateway has brought a session back after a restart, which it does in the background.
    /// One that is killed before that would come back after it.
    pub async fn wait_until_restored(&self, name: &str) {
        let deadline = Instant::now() + START_TIMEOUT;
        while !zellij_sessions(&self.dir).iter().any(|n| n == name) {
            assert!(Instant::now() < deadline, "{name} never ran in Zellij");
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        // The gateway looks for the session every 0.2 s, and can't stop until it has seen it.
        tokio::time::sleep(Duration::from_secs(1)).await;
    }

    fn kill_sessions(&self, names: &[String]) {
        let client = self.client();
        // Its own thread and runtime, because a drop can't wait on the one that the test runs in.
        let kill = async move {
            for name in names {
                let killed = client.kill(name).await;
                if !matches!(killed, Ok(()) | Err(Error::NotFound { .. })) {
                    eprintln!("could not kill {name}: {killed:?}");
                }
            }
        };
        let run = || tokio::runtime::Runtime::new().unwrap().block_on(kill);
        std::thread::scope(|scope| scope.spawn(run).join().unwrap());
    }
}

impl Drop for TestGateway {
    fn drop(&mut self) {
        let created = std::mem::take(&mut *self.created.lock().unwrap());
        if !created.is_empty() {
            self.kill_sessions(&created);
        }
        stop(&mut self.process);
        for name in zellij_sessions(&self.dir) {
            if created.contains(&name) {
                end_zellij_session(&self.dir, &self.dir.join("z"), &name);
            }
        }
        if let Err(error) = fs::remove_dir_all(&self.dir) {
            eprintln!("could not remove {}: {error}", self.dir.display());
        }
    }
}

fn check_tools() {
    let runs = |program: &str, args: &[&str]| {
        let mut command = Command::new(program);
        command
            .args(args)
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        command.status().is_ok_and(|status| status.success())
    };
    let tools = [
        ("ttyd", runs("ttyd", &["--version"])),
        ("zellij", runs("zellij", &["--version"])),
        (
            "python3 with the packages of requirements.txt",
            runs("python3", &["-c", "import aiohttp, jwt, yaml"]),
        ),
    ];
    let missing: Vec<&str> = tools.iter().filter(|t| !t.1).map(|t| t.0).collect();
    assert!(
        missing.is_empty(),
        "the live tests need {}",
        missing.join(", ")
    );
}

/// A new folder that only this user can read. Its path is short, because a Unix socket's can't be long.
fn new_dir() -> PathBuf {
    static NEXT: AtomicU32 = AtomicU32::new(0);
    loop {
        let number = NEXT.fetch_add(1, Ordering::Relaxed);
        let dir = PathBuf::from(format!("/tmp/dc.{:x}.{number}", std::process::id()));
        match DirBuilder::new().mode(0o700).create(&dir) {
            Ok(()) => {
                for name in ["home", "tmp", "z", "state", "work"] {
                    DirBuilder::new()
                        .mode(0o700)
                        .create(dir.join(name))
                        .unwrap();
                }
                return dir;
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(error) => panic!("could not create {}: {error}", dir.display()),
        }
    }
}

fn free_port() -> u16 {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    listener.local_addr().unwrap().port()
}

fn launch(dir: &Path, port: u16) -> Child {
    let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let log = File::create(dir.join("gateway.log")).unwrap();
    isolated("python3", dir)
        .args(["-m", "devbox.gateway.server"])
        .env("DEVBOX_STATE_DIR", dir.join("state"))
        .env("DEVBOX_WORKSPACE", dir.join("work"))
        .env("DEVBOX_SOCKET", dir.join("s.sock"))
        .env("DEVBOX_BIND_HOST", "127.0.0.1")
        .env("DEVBOX_PORT", port.to_string())
        .env("PYTHONPATH", repo.join("app").canonicalize().unwrap())
        .current_dir(dir)
        .stdin(Stdio::null())
        .stdout(log.try_clone().unwrap())
        .stderr(log)
        .spawn()
        .unwrap()
}

/// A command that gets nothing of this process's environment but `PATH`. Inside a devbox session the rest
/// points at the user's own gateway and terminals.
fn isolated(program: &str, dir: &Path) -> Command {
    let mut command = Command::new(program);
    command
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap())
        .env("LANG", "C.UTF-8")
        .env("TERM", "xterm-256color")
        .env("SHELL", "/bin/bash")
        .env("HOME", dir.join("home"))
        .env("TMPDIR", dir.join("tmp"))
        .env("ZELLIJ_SOCKET_DIR", dir.join("z"));
    command
}

/// SIGTERM lets the gateway stop its own programs. It gets killed only when it ignores that.
fn stop(process: &mut Child) {
    let pid = process.id().to_string();
    let _ = Command::new("kill").args(["-TERM", &pid]).status();
    let deadline = Instant::now() + STOP_TIMEOUT;
    while matches!(process.try_wait(), Ok(None)) {
        if Instant::now() > deadline {
            let _ = process.kill();
            let _ = process.wait();
            return;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// The names of the sessions that Zellij runs in this test's folder.
fn zellij_sessions(dir: &Path) -> Vec<String> {
    let list = isolated("zellij", dir)
        .args(["list-sessions", "--short"])
        .output()
        .unwrap();
    let names = String::from_utf8_lossy(&list.stdout).into_owned();
    names.lines().map(str::to_owned).collect()
}

/// The fallback for a session that the API could not end. It names that one session and its own socket
/// folder, because the machine may run other people's sessions.
fn end_zellij_session(dir: &Path, sockets: &Path, name: &str) {
    if !is_inside(dir, sockets) {
        eprintln!("left the session {name}: its sockets are not in the test's folder");
        return;
    }
    let _ = isolated("zellij", dir)
        .env("ZELLIJ_SOCKET_DIR", sockets)
        .args(["kill-session", name])
        .status();
}

/// Whether `path` is really below `dir`, with symlinks resolved. False when either is missing.
fn is_inside(dir: &Path, path: &Path) -> bool {
    match (dir.canonicalize(), path.canonicalize()) {
        (Ok(dir), Ok(path)) => path != dir && path.starts_with(&dir),
        _ => false,
    }
}

#[test]
fn only_sockets_in_the_tests_own_folder_are_touched() {
    let (dir, other) = (new_dir(), new_dir());
    std::os::unix::fs::symlink(other.join("z"), dir.join("link")).unwrap();
    assert!(is_inside(&dir, &dir.join("z")));
    for outside in [
        other.join("z"),
        dir.join("link"),
        dir.join("z/../../"),
        dir.join("missing"),
        dir.clone(),
    ] {
        assert!(!is_inside(&dir, &outside), "{}", outside.display());
    }
    fs::remove_dir_all(dir).unwrap();
    fs::remove_dir_all(other).unwrap();
}
