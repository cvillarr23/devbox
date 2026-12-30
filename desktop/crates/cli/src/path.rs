//! Where the control socket is. Its folder is only for the user, so no other user can reach the socket.

use std::env;
use std::path::PathBuf;

use crate::protocol::{Code, Failure};

/// The app's identifier in `tauri.conf.json`.
const APP: &str = "dev.devbox.desktop";
const SOCKET: &str = "control.sock";

/// The socket of this user's app, or why it can't have one.
pub fn socket() -> Result<PathBuf, Failure> {
    let folder = folder().ok_or_else(|| Failure::new(Code::NotRunning, NO_FOLDER))?;
    Ok(folder.join(APP).join(SOCKET))
}

#[cfg(target_os = "macos")]
const NO_FOLDER: &str = "HOME is not set, so the control socket has no place";
#[cfg(not(target_os = "macos"))]
const NO_FOLDER: &str = "XDG_RUNTIME_DIR is not set, so the control socket has no place";

#[cfg(target_os = "macos")]
fn folder() -> Option<PathBuf> {
    absolute("HOME").map(|home| home.join("Library/Application Support"))
}

/// Without this folder there is no socket: any other place, such as `/tmp`, is shared with other users.
#[cfg(not(target_os = "macos"))]
fn folder() -> Option<PathBuf> {
    absolute("XDG_RUNTIME_DIR")
}

fn absolute(variable: &str) -> Option<PathBuf> {
    let path = PathBuf::from(env::var_os(variable)?);
    path.is_absolute().then_some(path)
}
