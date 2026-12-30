//! `layout.json`: the window's layout, next to `gateways.toml`. No secret, prompt or path goes in here.
//!
//! The core keeps the file and its rules; it does not check the tree. `parseLayout` in the page does that,
//! in one place.

use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::Serialize;
use tauri::State;

use crate::gateways::replace;

/// A layout larger than this is refused.
const MAX_BYTES: usize = 1024 * 1024;

/// The layout version this app writes; a newer app's file is kept once before it is replaced.
const VERSION: f64 = 1.0;

/// The file's parsed JSON, or a problem when the file is there but can't be read.
#[derive(Debug, PartialEq, Serialize)]
pub struct Loaded {
    layout: Option<serde_json::Value>,
    problem: Option<String>,
}

/// The file. The lock keeps two saves apart.
pub struct Layout(Mutex<PathBuf>);

impl Layout {
    pub fn new(path: PathBuf) -> Self {
        Self(Mutex::new(path))
    }

    fn load(&self) -> Loaded {
        let path = self.0.lock().unwrap();
        match read(&path) {
            Ok(layout) => Loaded {
                layout,
                problem: None,
            },
            Err(problem) => Loaded {
                layout: None,
                problem: Some(problem),
            },
        }
    }

    fn save(&self, layout: serde_json::Value) -> Result<(), String> {
        let text = serde_json::to_string(&layout).map_err(|error| error.to_string())?;
        if text.len() > MAX_BYTES {
            return Err(format!("the layout is more than {MAX_BYTES} bytes"));
        }
        let path = self.0.lock().unwrap();
        keep_newer(&path)?;
        replace(&path, &text).map_err(|error| error.to_string())
    }
}

/// A missing file is no layout and no problem. An unreadable or broken one is a problem, and stays untouched.
fn read(path: &Path) -> Result<Option<serde_json::Value>, String> {
    let text = match fs::read_to_string(path) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
        read => read.map_err(|error| error.to_string())?,
    };
    serde_json::from_str(&text)
        .map(Some)
        .map_err(|error| error.to_string())
}

/// A file from a newer app is copied to `layout.json.bak` before a save replaces it.
fn keep_newer(path: &Path) -> Result<(), String> {
    let bytes = match fs::read(path) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(()),
        read => read.map_err(|error| error.to_string())?,
    };
    if !is_newer(&bytes) {
        return Ok(());
    }
    let text = String::from_utf8(bytes).map_err(|error| error.to_string())?;
    replace(&backup_path(path), &text).map_err(|error| error.to_string())
}

fn is_newer(bytes: &[u8]) -> bool {
    let Ok(value) = serde_json::from_slice::<serde_json::Value>(bytes) else {
        return false;
    };
    value
        .get("version")
        .and_then(serde_json::Value::as_f64)
        .is_some_and(|version| version > VERSION)
}

fn backup_path(path: &Path) -> PathBuf {
    let mut name = path.as_os_str().to_os_string();
    name.push(".bak");
    PathBuf::from(name)
}

#[tauri::command]
pub async fn layout(state: State<'_, Layout>) -> Result<Loaded, String> {
    Ok(state.load())
}

#[tauri::command]
pub async fn layout_save(
    state: State<'_, Layout>,
    layout: serde_json::Value,
) -> Result<(), String> {
    state.save(layout)
}

#[cfg(test)]
mod tests {
    use serde_json::json;
    use uuid::Uuid;

    use super::*;

    fn folder() -> PathBuf {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        folder
    }

    fn remove(path: &Path) {
        fs::remove_dir_all(path.parent().unwrap()).unwrap();
    }

    fn sample() -> serde_json::Value {
        json!({
            "version": 1,
            "tabs": [{
                "id": "t",
                "root": {"kind": "pane", "id": "p", "session": null},
                "focus": "p",
                "zoomed": null
            }],
            "current": "t"
        })
    }

    #[test]
    fn a_save_is_there_after_a_reload() {
        let root = folder();
        let path = root.join("layout.json");
        Layout::new(path.clone()).save(sample()).unwrap();
        let loaded = Layout::new(path.clone()).load();
        assert_eq!(loaded.layout, Some(sample()));
        assert_eq!(loaded.problem, None);
        remove(&path);
    }

    #[test]
    fn a_missing_file_is_no_layout_and_no_problem() {
        let root = folder();
        let path = root.join("layout.json");
        let loaded = Layout::new(path.clone()).load();
        assert_eq!(
            loaded,
            Loaded {
                layout: None,
                problem: None
            }
        );
        assert!(!path.exists());
        remove(&path);
    }

    #[test]
    fn a_broken_file_is_reported_and_not_changed() {
        let root = folder();
        let path = root.join("layout.json");
        fs::write(&path, "{not json").unwrap();
        let loaded = Layout::new(path.clone()).load();
        assert_eq!(loaded.layout, None);
        assert!(loaded.problem.is_some());
        assert_eq!(fs::read_to_string(&path).unwrap(), "{not json");
        remove(&path);
    }

    #[test]
    fn a_newer_file_is_kept_once_before_a_save_replaces_it() {
        let root = folder();
        let path = root.join("layout.json");
        let newer = r#"{"version": 2, "future": true}"#;
        fs::write(&path, newer).unwrap();
        Layout::new(path.clone()).save(sample()).unwrap();
        let backup = root.join("layout.json.bak");
        assert_eq!(fs::read_to_string(&backup).unwrap(), newer);
        assert_eq!(Layout::new(path.clone()).load().layout, Some(sample()));

        let second = json!({"version": 1, "tabs": [], "current": "x"});
        Layout::new(path.clone()).save(second.clone()).unwrap();
        assert_eq!(fs::read_to_string(&backup).unwrap(), newer);
        assert_eq!(Layout::new(path.clone()).load().layout, Some(second));
        remove(&path);
    }

    #[test]
    fn a_file_that_is_not_utf8_is_reported_and_can_be_replaced() {
        let root = folder();
        let path = root.join("layout.json");
        fs::write(&path, [0xff, 0xfe, 0x00]).unwrap();
        let loaded = Layout::new(path.clone()).load();
        assert_eq!(loaded.layout, None);
        assert!(loaded.problem.is_some());
        Layout::new(path.clone()).save(sample()).unwrap();
        assert_eq!(Layout::new(path.clone()).load().layout, Some(sample()));
        remove(&path);
    }

    #[test]
    fn a_layout_more_than_one_megabyte_is_refused_and_not_written() {
        let root = folder();
        let path = root.join("layout.json");
        Layout::new(path.clone()).save(sample()).unwrap();
        let big = json!({"version": 1, "tabs": [], "padding": "x".repeat(MAX_BYTES)});
        assert!(Layout::new(path.clone()).save(big).is_err());
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            serde_json::to_string(&sample()).unwrap()
        );
        remove(&path);
    }
}
