//! `keymap.toml`: the keys the user changed from the app's defaults, next to `gateways.toml`.
//!
//! The file has a table `bindings` whose keys are command ids and whose values are chords. This module only
//! reads the strings; the page knows the command ids and chord grammar and reports what it cannot use. A
//! missing file is the defaults. A file that cannot be read is named and left alone.

use std::collections::BTreeMap;
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

use serde::Serialize;
use tauri::State;
use toml::{Table, Value};

use crate::settings::Unreadable;

const BINDINGS: &str = "bindings";

/// The string entries of `keymap.toml`, with anything the core could not read.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct KeymapAnswer {
    bindings: BTreeMap<String, String>,
    unreadable: Unreadable,
}

/// The path to `keymap.toml`. Only the page changes bindings, so there is no writer here.
pub struct Keymap {
    path: PathBuf,
}

impl Keymap {
    pub fn new(path: PathBuf) -> Self {
        Self { path }
    }

    pub fn answer(&self) -> KeymapAnswer {
        read(&self.path)
    }
}

fn read(path: &Path) -> KeymapAnswer {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(error) if error.kind() == ErrorKind::NotFound => return KeymapAnswer::default(),
        Err(_) => return unreadable_file(),
    };
    let document: Table = match toml::from_str(&text) {
        Ok(document) => document,
        Err(_) => return unreadable_file(),
    };
    match document.get(BINDINGS) {
        None => KeymapAnswer::default(),
        Some(Value::Table(table)) => answer_from(table),
        Some(_) => KeymapAnswer {
            bindings: BTreeMap::new(),
            unreadable: Unreadable::new(false, vec![BINDINGS.to_owned()]),
        },
    }
}

fn unreadable_file() -> KeymapAnswer {
    KeymapAnswer {
        bindings: BTreeMap::new(),
        unreadable: Unreadable::new(true, Vec::new()),
    }
}

fn answer_from(table: &Table) -> KeymapAnswer {
    let mut bindings = BTreeMap::new();
    let mut keys = Vec::new();
    for (command, value) in table {
        match value {
            Value::String(chord) => {
                bindings.insert(command.clone(), chord.clone());
            }
            _ => keys.push(command.clone()),
        }
    }
    KeymapAnswer {
        bindings,
        unreadable: Unreadable::new(false, keys),
    }
}

#[tauri::command]
pub async fn keymap_read(keymap: State<'_, Keymap>) -> Result<KeymapAnswer, String> {
    Ok(keymap.answer())
}

#[cfg(test)]
mod tests {
    use uuid::Uuid;

    use super::*;

    fn with_file(text: &str) -> (Keymap, PathBuf) {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join("keymap.toml");
        fs::write(&path, text).unwrap();
        (Keymap::new(path.clone()), path)
    }

    fn with_folder() -> (Keymap, PathBuf) {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join("keymap.toml");
        (Keymap::new(path.clone()), path)
    }

    fn remove(path: &Path) {
        fs::remove_dir_all(path.parent().unwrap()).unwrap();
    }

    #[test]
    fn a_missing_file_is_the_defaults() {
        let (keymap, path) = with_folder();
        let answer = keymap.answer();
        assert!(answer.bindings.is_empty());
        assert!(!answer.unreadable.file);
        assert!(answer.unreadable.keys.is_empty());
        assert!(!path.exists());
        remove(&path);
    }

    #[test]
    fn the_bindings_table_is_read() {
        let (keymap, path) = with_file(
            "[bindings]\n\"layout.split-right\" = \"meta+alt+x\"\n\"session.help\" = \"ctrl+shift+h\"\n",
        );
        let answer = keymap.answer();
        assert_eq!(
            answer
                .bindings
                .get("layout.split-right")
                .map(String::as_str),
            Some("meta+alt+x")
        );
        assert_eq!(
            answer.bindings.get("session.help").map(String::as_str),
            Some("ctrl+shift+h")
        );
        assert!(!answer.unreadable.file);
        assert!(answer.unreadable.keys.is_empty());
        remove(&path);
    }

    #[test]
    fn a_non_string_binding_is_named_and_the_other_bindings_stay() {
        let (keymap, path) = with_file(
            "[bindings]\n\"layout.split-right\" = 3\n\"layout.close\" = \"meta+shift+w\"\n",
        );
        let answer = keymap.answer();
        assert_eq!(answer.bindings.len(), 1);
        assert!(!answer.unreadable.file);
        assert_eq!(
            answer.unreadable.keys,
            vec!["layout.split-right".to_owned()]
        );
        remove(&path);
    }

    #[test]
    fn a_path_that_cannot_be_read_is_reported() {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join("keymap.toml");
        fs::create_dir(&path).unwrap();
        let keymap = Keymap::new(path.clone());
        let answer = keymap.answer();
        assert!(answer.bindings.is_empty());
        assert!(answer.unreadable.file);
        assert!(answer.unreadable.keys.is_empty());
        remove(&path);
    }

    #[test]
    fn a_file_that_is_not_a_table_is_reported_and_left_alone() {
        let (keymap, path) = with_file("[bindings\n\"layout.close\" = \"meta+w\"\n");
        let answer = keymap.answer();
        assert!(answer.bindings.is_empty());
        assert!(answer.unreadable.file);
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "[bindings\n\"layout.close\" = \"meta+w\"\n"
        );
        remove(&path);
    }

    #[test]
    fn a_bindings_value_that_is_not_a_table_is_named() {
        let (keymap, path) = with_file("bindings = 3\n");
        let answer = keymap.answer();
        assert!(answer.bindings.is_empty());
        assert!(!answer.unreadable.file);
        assert_eq!(answer.unreadable.keys, vec!["bindings".to_owned()]);
        remove(&path);
    }
}
