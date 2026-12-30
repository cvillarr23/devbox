//! The socket itself: who may use it, and one line in for one line out.

use std::fs::{self, DirBuilder, File, OpenOptions, Permissions, TryLockError};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use devbox_desktop_cli::protocol::{Answer, Code, Failure, MAX_LINE};
use serde_json::Value;
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::{UnixListener, UnixStream};
use tokio::sync::Semaphore;
use tokio::time::sleep;

use super::methods::Methods;

/// Open connections. One more is told to come back later.
pub const MAX_CONNECTIONS: usize = 32;

/// The pause after a failed accept, which fails again at once while the app has no file left to open.
const PAUSE: Duration = Duration::from_secs(1);

pub struct Server {
    listener: UnixListener,
    /// Held for as long as the socket is this app's.
    _lock: File,
}

impl Server {
    /// Listens at SOCKET, in a folder that only the user can enter. Call it in a tokio runtime.
    pub fn open(socket: &Path) -> Result<Self, String> {
        let folder = socket.parent().ok_or("the socket has no folder")?;
        make_private(folder).map_err(|error| format!("{}: {error}", folder.display()))?;
        let lock = lock(&socket.with_extension("lock"))?;
        let listener = bind(socket).map_err(|error| format!("{}: {error}", socket.display()))?;
        Ok(Self {
            listener,
            _lock: lock,
        })
    }

    /// Nothing that a connection does ends this.
    pub async fn run(self, methods: Arc<Methods>) {
        let places = Arc::new(Semaphore::new(MAX_CONNECTIONS));
        loop {
            let Ok((stream, _)) = self.listener.accept().await else {
                sleep(PAUSE).await;
                continue;
            };
            if !is_own(&stream) {
                continue;
            }
            let (methods, place) = (methods.clone(), places.clone().try_acquire_owned());
            tokio::spawn(async move {
                // An error is the other side going away.
                let _ = match place {
                    Ok(_place) => serve(stream, &methods).await,
                    Err(_) => turn_away(stream).await,
                };
            });
        }
    }
}

/// An older folder may be open to others, so its mode is set each time.
fn make_private(folder: &Path) -> io::Result<()> {
    DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(folder)?;
    fs::set_permissions(folder, Permissions::from_mode(0o700))
}

/// Whoever holds the lock owns the socket, so a second app never takes the first one's away. The system lets
/// the lock go when the app ends, also after a crash.
fn lock(path: &Path) -> Result<File, String> {
    let file = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(path)
        .map_err(|error| format!("{}: {error}", path.display()))?;
    match file.try_lock() {
        Ok(()) => Ok(file),
        Err(TryLockError::WouldBlock) => Err("another Devbox Desktop has it".to_owned()),
        Err(TryLockError::Error(error)) => Err(format!("{}: {error}", path.display())),
    }
}

/// Takes the place of a socket that an ended app left. Call it with the lock held.
fn bind(socket: &Path) -> io::Result<UnixListener> {
    match fs::remove_file(socket) {
        Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
        _ => {}
    }
    let listener = UnixListener::bind(socket)?;
    fs::set_permissions(socket, Permissions::from_mode(0o600))?;
    Ok(listener)
}

/// The modes keep other users out already. This holds also when somebody changed them.
fn is_own(stream: &UnixStream) -> bool {
    // SAFETY: `geteuid` takes nothing and always succeeds.
    let own = unsafe { libc::geteuid() };
    stream.peer_cred().is_ok_and(|peer| peer.uid() == own)
}

async fn serve(stream: UnixStream, methods: &Methods) -> io::Result<()> {
    let mut stream = BufReader::new(stream);
    loop {
        let mut line = Vec::new();
        let limit = MAX_LINE as u64 + 1;
        (&mut stream)
            .take(limit)
            .read_until(b'\n', &mut line)
            .await?;
        if line.is_empty() {
            return Ok(());
        }
        if line.len() > MAX_LINE {
            // What follows is the rest of this line, so there is no next request to find.
            let message = format!("a line is longer than {MAX_LINE} bytes");
            return refuse(stream.get_mut(), Code::BadRequest, &message).await;
        }
        if !line.trim_ascii().is_empty() {
            send(stream.get_mut(), &methods.answer(&line).await).await?;
        }
    }
}

async fn turn_away(mut stream: UnixStream) -> io::Result<()> {
    let message = format!("{MAX_CONNECTIONS} connections are open already");
    refuse(&mut stream, Code::Busy, &message).await
}

async fn refuse(stream: &mut UnixStream, code: Code, message: &str) -> io::Result<()> {
    let failure = Failure::new(code, message);
    send(stream, &Answer::new(Value::Null, Err(failure))).await
}

async fn send(stream: &mut UnixStream, answer: &Answer) -> io::Result<()> {
    let mut line = serde_json::to_vec(answer)?;
    line.push(b'\n');
    stream.write_all(&line).await
}
