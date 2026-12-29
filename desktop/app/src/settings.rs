//! `settings.toml`: the app's own settings, next to `gateways.toml`. No secret goes in here.
//!
//! The terminal's are in the table `terminal`: `font_family` (text), `font_size` (pixels) and `option_as_meta`
//! (true or false). A key that is unknown stays in the file, so an older app doesn't delete what a newer one
//! saved. A value that can't be used counts as not set.

use std::fs;
use std::ops::RangeInclusive;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::State;
use toml::{Table, Value};

use crate::gateways::replace;

const TERMINAL: &str = "terminal";
const FONT_SIZES: RangeInclusive<i64> = 6..=40;

/// How every terminal is drawn, and what its Option key does.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TerminalSettings {
    /// Empty for the app's own font.
    font_family: String,
    font_size: i64,
    /// On macOS, Option sends Meta (Escape) instead of typing special characters.
    option_as_meta: bool,
}

impl Default for TerminalSettings {
    fn default() -> Self {
        Self {
            font_family: String::new(),
            font_size: 13,
            option_as_meta: false,
        }
    }
}

impl TerminalSettings {
    fn from_table(table: &Table) -> Self {
        let default = Self::default();
        let text = |key| table.get(key).and_then(Value::as_str).map(str::to_owned);
        let size = table.get("font_size").and_then(Value::as_integer);
        let meta = table.get("option_as_meta").and_then(Value::as_bool);
        Self {
            font_family: text("font_family").unwrap_or(default.font_family),
            font_size: size
                .filter(|size| FONT_SIZES.contains(size))
                .unwrap_or(default.font_size),
            option_as_meta: meta.unwrap_or(default.option_as_meta),
        }
    }

    fn write_to(self, table: &mut Table) {
        table.insert("font_family".to_owned(), self.font_family.into());
        table.insert("font_size".to_owned(), self.font_size.into());
        table.insert("option_as_meta".to_owned(), self.option_as_meta.into());
    }
}

/// The file. The lock keeps two changes from writing over each other.
pub struct Settings(Mutex<PathBuf>);

impl Settings {
    pub fn new(path: PathBuf) -> Self {
        Self(Mutex::new(path))
    }

    fn terminal(&self) -> TerminalSettings {
        let path = self.0.lock().unwrap();
        match read(&path).get(TERMINAL) {
            Some(Value::Table(table)) => TerminalSettings::from_table(table),
            _ => TerminalSettings::default(),
        }
    }

    fn save_terminal(&self, settings: TerminalSettings) -> Result<(), String> {
        if !FONT_SIZES.contains(&settings.font_size) {
            let (least, most) = FONT_SIZES.into_inner();
            return Err(format!("the font size must be {least} to {most}"));
        }
        let path = self.0.lock().unwrap();
        let mut document = read(&path);
        let mut table = match document.remove(TERMINAL) {
            Some(Value::Table(table)) => table,
            _ => Table::new(),
        };
        settings.write_to(&mut table);
        document.insert(TERMINAL.to_owned(), table.into());
        let text = toml::to_string_pretty(&document).map_err(|error| error.to_string())?;
        replace(&path, &text).map_err(|error| error.to_string())
    }
}

/// A file that is missing or can't be read has no settings. It is replaced only when the user changes one.
fn read(path: &Path) -> Table {
    let text = fs::read_to_string(path).unwrap_or_default();
    toml::from_str(&text).unwrap_or_default()
}

#[tauri::command]
pub async fn terminal_settings(settings: State<'_, Settings>) -> Result<TerminalSettings, String> {
    Ok(settings.terminal())
}

#[tauri::command]
pub async fn terminal_settings_save(
    store: State<'_, Settings>,
    settings: TerminalSettings,
) -> Result<(), String> {
    store.save_terminal(settings)
}

#[cfg(test)]
mod tests {
    use uuid::Uuid;

    use super::*;

    /// Settings in a folder of their own, with this file.
    fn with_file(text: &str) -> (Settings, PathBuf) {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join("settings.toml");
        fs::write(&path, text).unwrap();
        (Settings::new(path.clone()), path)
    }

    fn remove(path: &Path) {
        fs::remove_dir_all(path.parent().unwrap()).unwrap();
    }

    fn large() -> TerminalSettings {
        TerminalSettings {
            font_family: "Menlo".to_owned(),
            font_size: 18,
            option_as_meta: true,
        }
    }

    #[test]
    fn a_change_is_there_afterwards_and_unknown_keys_stay() {
        let (settings, path) = with_file("later = 1\n[terminal]\nfont_size = 14\nbell = \"off\"\n");
        assert_eq!(settings.terminal().font_size, 14);
        settings.save_terminal(large()).unwrap();
        assert_eq!(Settings::new(path.clone()).terminal(), large());
        let document = read(&path);
        assert_eq!(document["later"].as_integer(), Some(1));
        assert_eq!(document[TERMINAL]["bell"].as_str(), Some("off"));
        remove(&path);
    }

    #[test]
    fn a_value_that_cannot_be_used_is_the_default() {
        let (settings, path) =
            with_file("[terminal]\nfont_size = 900\nfont_family = 3\noption_as_meta = true\n");
        let expected = TerminalSettings {
            option_as_meta: true,
            ..TerminalSettings::default()
        };
        assert_eq!(settings.terminal(), expected);
        remove(&path);
    }

    #[test]
    fn a_broken_file_is_kept_until_a_setting_changes() {
        let (settings, path) = with_file("[terminal");
        assert_eq!(settings.terminal(), TerminalSettings::default());
        assert_eq!(fs::read_to_string(&path).unwrap(), "[terminal");
        settings.save_terminal(large()).unwrap();
        assert_eq!(settings.terminal(), large());
        remove(&path);
    }

    #[test]
    fn a_size_that_cannot_be_read_is_refused() {
        let (settings, path) = with_file("");
        let tiny = TerminalSettings {
            font_size: 1,
            ..large()
        };
        assert!(settings.save_terminal(tiny).is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), "");
        remove(&path);
    }
}
