//! `last-session.json`: the session the app opened last, next to `gateways.toml`. Only its gateway id and
//! uid, never a name. A missing or broken file means no saved session.

use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::State;

use crate::gateways::replace;

/// The gateway and uid of the last opened session.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct LastSession {
    gateway: String,
    uid: String,
}

/// The file. The lock keeps two saves apart.
pub struct LastSessionStore(Mutex<PathBuf>);

impl LastSessionStore {
    pub fn new(path: PathBuf) -> Self {
        Self(Mutex::new(path))
    }

    fn load(&self) -> Option<LastSession> {
        let path = self.0.lock().unwrap();
        read(&path)
    }

    fn save(&self, session: LastSession) -> Result<(), String> {
        if session.gateway.is_empty() || session.uid.is_empty() {
            return Err("the session needs a gateway and a uid".to_owned());
        }
        let text = serde_json::to_string(&session).map_err(|error| error.to_string())?;
        let path = self.0.lock().unwrap();
        replace(&path, &text).map_err(|error| error.to_string())
    }
}

fn read(path: &Path) -> Option<LastSession> {
    let text = fs::read_to_string(path).ok()?;
    serde_json::from_str(&text).ok()
}

#[tauri::command]
pub async fn last_session(
    store: State<'_, LastSessionStore>,
) -> Result<Option<LastSession>, String> {
    Ok(store.load())
}

#[tauri::command]
pub async fn last_session_save(
    store: State<'_, LastSessionStore>,
    session: LastSession,
) -> Result<(), String> {
    store.save(session)
}

#[cfg(test)]
mod tests {
    use uuid::Uuid;

    use super::*;

    fn with_folder() -> (LastSessionStore, PathBuf) {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join("last-session.json");
        (LastSessionStore::new(path.clone()), path)
    }

    fn remove(path: &Path) {
        let _ = fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn a_missing_file_has_no_saved_session() {
        let (store, path) = with_folder();
        assert_eq!(store.load(), None);
        assert!(!path.exists());
        remove(&path);
    }

    #[test]
    fn a_saved_session_is_read_back_by_gateway_and_uid() {
        let (store, path) = with_folder();
        let saved = LastSession {
            gateway: "work".to_owned(),
            uid: "u-1".to_owned(),
        };
        store.save(saved.clone()).unwrap();
        assert_eq!(LastSessionStore::new(path.clone()).load(), Some(saved));
        remove(&path);
    }

    #[test]
    fn a_broken_file_has_no_saved_session_and_a_save_replaces_it() {
        let (store, path) = with_folder();
        fs::write(&path, "{not json").unwrap();
        assert_eq!(store.load(), None);
        let saved = LastSession {
            gateway: "home".to_owned(),
            uid: "u-2".to_owned(),
        };
        store.save(saved.clone()).unwrap();
        assert_eq!(store.load(), Some(saved));
        remove(&path);
    }

    #[test]
    fn a_session_without_a_gateway_or_uid_is_refused() {
        let (store, path) = with_folder();
        assert!(
            store
                .save(LastSession {
                    gateway: String::new(),
                    uid: "u-1".to_owned(),
                })
                .is_err()
        );
        assert!(!path.exists());
        remove(&path);
    }
}
