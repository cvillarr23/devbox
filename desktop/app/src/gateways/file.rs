//! `gateways.toml`: the gateways the user added, without their secrets.

use std::fs;
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use url::Url;

/// How the app signs in to a gateway.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum AuthKind {
    /// With the access token, which is in the keychain.
    Token,
    /// Not at all: a proxy in front of the gateway authenticates.
    Proxy,
}

/// One gateway as the file has it.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct Saved {
    /// Random, and never changed: layouts and the keychain use it.
    pub id: String,
    pub label: String,
    pub base_url: Url,
    pub auth: AuthKind,
}

#[derive(Default, Deserialize, Serialize)]
struct Document {
    #[serde(default, rename = "gateway")]
    gateways: Vec<Saved>,
}

/// The gateways, or why the file can't be read. A file that doesn't exist has none.
pub fn read(path: &Path) -> Result<Vec<Saved>, String> {
    let text = match fs::read_to_string(path) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Vec::new()),
        read => read.map_err(|e| e.to_string())?,
    };
    let document: Document = toml::from_str(&text).map_err(|e| e.to_string())?;
    Ok(document.gateways)
}

/// Replaces the file in one step, so that a crash leaves the old one or the new one.
pub fn write(path: &Path, gateways: &[Saved]) -> Result<(), String> {
    let gateways = gateways.to_vec();
    let text = toml::to_string_pretty(&Document { gateways }).map_err(|e| e.to_string())?;
    replace(path, &text).map_err(|e| e.to_string())
}

/// Writes a whole file in one step, and its folder if there is none.
pub fn replace(path: &Path, text: &str) -> std::io::Result<()> {
    if let Some(folder) = path.parent() {
        fs::create_dir_all(folder)?;
    }
    let mut name = path.as_os_str().to_os_string();
    name.push(".new");
    let temporary = PathBuf::from(name);
    let mut file = fs::File::create(&temporary)?;
    file.write_all(text.as_bytes())?;
    file.sync_all()?;
    fs::rename(&temporary, path)
}
