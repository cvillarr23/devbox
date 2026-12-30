//! `settings.toml`: the app's own settings, next to `gateways.toml`. No secret goes in here.
//!
//! The table `notifications` belongs to `attention/quiet.rs`. The terminal's are in the table `terminal`:
//! `font_family` (text), `font_size` (pixels) and `option_as_meta` (true or false). Startup has the table
//! `startup` with `open_on` (`overview` or `last-session`), and the cards above the terminals have the table
//! `prompts` with `show_cards` (true or false). A key that is unknown stays in the file, so an older app
//! doesn't delete what a newer one saved. A value that can't be used counts as not set, and the answer names it.

use std::fs;
use std::io::ErrorKind;
use std::ops::RangeInclusive;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::State;
use toml::{Table, Value};

use crate::gateways::replace;

const TERMINAL: &str = "terminal";
const STARTUP: &str = "startup";
const PROMPTS: &str = "prompts";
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

/// What the app opens on at launch.
#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum OpenOn {
    #[default]
    Overview,
    LastSession,
}

impl OpenOn {
    fn parse(text: &str) -> Option<Self> {
        match text {
            "overview" => Some(Self::Overview),
            "last-session" => Some(Self::LastSession),
            _ => None,
        }
    }

    fn as_str(&self) -> &'static str {
        match self {
            Self::Overview => "overview",
            Self::LastSession => "last-session",
        }
    }
}

/// What the app opens on.
#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartupSettings {
    open_on: OpenOn,
}

/// Whether a prompt can be answered on a card above its terminal.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PromptSettings {
    show_cards: bool,
}

impl Default for PromptSettings {
    fn default() -> Self {
        Self { show_cards: true }
    }
}

/// What in `settings.toml` could not be used: the whole file, or named keys such as `terminal.font_size`.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Unreadable {
    pub(crate) file: bool,
    pub(crate) keys: Vec<String>,
}

impl Unreadable {
    pub fn new(file: bool, keys: Vec<String>) -> Self {
        Self { file, keys }
    }
}

/// The settings as the core read them, with any value or file that could not be read.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct SettingsAnswer {
    settings: TerminalSettings,
    unreadable: Unreadable,
}

/// The startup settings as the core read them, with any value or file that could not be read.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct StartupAnswer {
    settings: StartupSettings,
    unreadable: Unreadable,
}

/// The prompt settings as the core read them, with any value or file that could not be read.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct PromptSettingsAnswer {
    settings: PromptSettings,
    unreadable: Unreadable,
}

impl TerminalSettings {
    fn from_table(table: &Table, unreadable: &mut Vec<String>) -> Self {
        let default = Self::default();
        Self {
            font_family: text(table, "font_family", default.font_family, unreadable),
            font_size: font_size(table, default.font_size, unreadable),
            option_as_meta: boolean(
                table,
                TERMINAL,
                "option_as_meta",
                default.option_as_meta,
                unreadable,
            ),
        }
    }

    fn write_to(&self, table: &mut Table) {
        table.insert("font_family".to_owned(), self.font_family.clone().into());
        table.insert("font_size".to_owned(), self.font_size.into());
        table.insert("option_as_meta".to_owned(), self.option_as_meta.into());
    }
}

fn key(name: &str) -> String {
    format!("{TERMINAL}.{name}")
}

fn startup_key(name: &str) -> String {
    format!("{STARTUP}.{name}")
}

fn text(table: &Table, name: &str, default: String, unreadable: &mut Vec<String>) -> String {
    match table.get(name) {
        None => default,
        Some(Value::String(value)) => value.clone(),
        Some(_) => {
            unreadable.push(key(name));
            default
        }
    }
}

fn font_size(table: &Table, default: i64, unreadable: &mut Vec<String>) -> i64 {
    match table.get("font_size") {
        None => default,
        Some(Value::Integer(size)) if FONT_SIZES.contains(size) => *size,
        Some(_) => {
            unreadable.push(key("font_size"));
            default
        }
    }
}

impl StartupSettings {
    fn from_table(table: &Table, unreadable: &mut Vec<String>) -> Self {
        let open_on = match table.get("open_on") {
            None => OpenOn::default(),
            Some(Value::String(text)) => match OpenOn::parse(text) {
                Some(open_on) => open_on,
                None => {
                    unreadable.push(startup_key("open_on"));
                    OpenOn::default()
                }
            },
            Some(_) => {
                unreadable.push(startup_key("open_on"));
                OpenOn::default()
            }
        };
        Self { open_on }
    }

    fn write_to(&self, table: &mut Table) {
        table.insert(
            "open_on".to_owned(),
            self.open_on.as_str().to_owned().into(),
        );
    }
}

impl PromptSettings {
    fn from_table(table: &Table, unreadable: &mut Vec<String>) -> Self {
        let default = Self::default().show_cards;
        Self {
            show_cards: boolean(table, PROMPTS, "show_cards", default, unreadable),
        }
    }

    fn write_to(&self, table: &mut Table) {
        table.insert("show_cards".to_owned(), self.show_cards.into());
    }
}

/// SECTION is the name of TABLE, for the key that can't be used.
fn boolean(
    table: &Table,
    section: &str,
    name: &str,
    default: bool,
    unreadable: &mut Vec<String>,
) -> bool {
    match table.get(name) {
        None => default,
        Some(Value::Boolean(value)) => *value,
        Some(_) => {
            unreadable.push(format!("{section}.{name}"));
            default
        }
    }
}

/// The file. The lock keeps two changes from writing over each other.
pub struct Settings(Mutex<PathBuf>);

impl Settings {
    pub fn new(path: PathBuf) -> Self {
        Self(Mutex::new(path))
    }

    fn answer(&self) -> SettingsAnswer {
        let path = self.0.lock().unwrap();
        read_answer(&path)
    }

    fn startup_answer(&self) -> StartupAnswer {
        let path = self.0.lock().unwrap();
        read_startup_answer(&path)
    }

    fn prompt_answer(&self) -> PromptSettingsAnswer {
        let path = self.0.lock().unwrap();
        read_prompt_answer(&path)
    }

    /// What the file has under NAME, and whether the whole file was unreadable.
    pub fn table(&self, name: &str) -> (Option<Value>, bool) {
        let path = self.0.lock().unwrap();
        let mut loaded = read(&path);
        (loaded.document.remove(name), loaded.unreadable)
    }

    /// Changes the table NAME and keeps the rest of the file, including the keys CHANGE leaves alone.
    pub fn change_table(&self, name: &str, change: impl FnOnce(&mut Table)) -> Result<(), String> {
        let path = self.0.lock().unwrap();
        let mut document = read(&path).document;
        let mut table = match document.remove(name) {
            Some(Value::Table(table)) => table,
            _ => Table::new(),
        };
        change(&mut table);
        document.insert(name.to_owned(), table.into());
        let text = toml::to_string_pretty(&document).map_err(|error| error.to_string())?;
        replace(&path, &text).map_err(|error| error.to_string())
    }

    fn save_terminal(&self, settings: TerminalSettings) -> Result<SettingsAnswer, String> {
        if !FONT_SIZES.contains(&settings.font_size) {
            let (least, most) = FONT_SIZES.into_inner();
            return Err(format!("the font size must be {least} to {most}"));
        }
        self.change_table(TERMINAL, |table| settings.write_to(table))?;
        Ok(SettingsAnswer {
            settings,
            unreadable: Unreadable::default(),
        })
    }

    fn save_startup(&self, settings: StartupSettings) -> Result<StartupAnswer, String> {
        self.change_table(STARTUP, |table| settings.write_to(table))?;
        Ok(StartupAnswer {
            settings,
            unreadable: Unreadable::default(),
        })
    }

    fn save_prompts(&self, settings: PromptSettings) -> Result<PromptSettingsAnswer, String> {
        self.change_table(PROMPTS, |table| settings.write_to(table))?;
        Ok(PromptSettingsAnswer {
            settings,
            unreadable: Unreadable::default(),
        })
    }
}

/// The document as it was read, and whether the whole file was unreadable. Reading never changes it.
struct Loaded {
    document: Table,
    unreadable: bool,
}

/// A file that is missing has no settings and is not an error. One that can't be read or parsed has no
/// settings either, and is replaced only when the user changes one.
fn read(path: &Path) -> Loaded {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(error) if error.kind() == ErrorKind::NotFound => {
            return Loaded {
                document: Table::new(),
                unreadable: false,
            };
        }
        Err(_) => {
            return Loaded {
                document: Table::new(),
                unreadable: true,
            };
        }
    };
    match toml::from_str(&text) {
        Ok(document) => Loaded {
            document,
            unreadable: false,
        },
        Err(_) => Loaded {
            document: Table::new(),
            unreadable: true,
        },
    }
}

fn read_startup_answer(path: &Path) -> StartupAnswer {
    let loaded = read(path);
    let mut keys = Vec::new();
    let settings = match loaded.document.get(STARTUP) {
        Some(Value::Table(table)) => StartupSettings::from_table(table, &mut keys),
        None => StartupSettings::default(),
        Some(_) => {
            keys.push(STARTUP.to_owned());
            StartupSettings::default()
        }
    };
    StartupAnswer {
        settings,
        unreadable: Unreadable {
            file: loaded.unreadable,
            keys,
        },
    }
}

fn read_prompt_answer(path: &Path) -> PromptSettingsAnswer {
    let loaded = read(path);
    let mut keys = Vec::new();
    let settings = match loaded.document.get(PROMPTS) {
        Some(Value::Table(table)) => PromptSettings::from_table(table, &mut keys),
        None => PromptSettings::default(),
        Some(_) => {
            keys.push(PROMPTS.to_owned());
            PromptSettings::default()
        }
    };
    PromptSettingsAnswer {
        settings,
        unreadable: Unreadable {
            file: loaded.unreadable,
            keys,
        },
    }
}

fn read_answer(path: &Path) -> SettingsAnswer {
    let loaded = read(path);
    let mut keys = Vec::new();
    let settings = match loaded.document.get(TERMINAL) {
        Some(Value::Table(table)) => TerminalSettings::from_table(table, &mut keys),
        None => TerminalSettings::default(),
        Some(_) => {
            keys.push(TERMINAL.to_owned());
            TerminalSettings::default()
        }
    };
    SettingsAnswer {
        settings,
        unreadable: Unreadable {
            file: loaded.unreadable,
            keys,
        },
    }
}

#[tauri::command]
pub async fn terminal_settings(settings: State<'_, Settings>) -> Result<SettingsAnswer, String> {
    Ok(settings.answer())
}

#[tauri::command]
pub async fn terminal_settings_save(
    store: State<'_, Settings>,
    settings: TerminalSettings,
) -> Result<SettingsAnswer, String> {
    store.save_terminal(settings)
}

#[tauri::command]
pub async fn startup_settings(settings: State<'_, Settings>) -> Result<StartupAnswer, String> {
    Ok(settings.startup_answer())
}

#[tauri::command]
pub async fn startup_settings_save(
    store: State<'_, Settings>,
    settings: StartupSettings,
) -> Result<StartupAnswer, String> {
    store.save_startup(settings)
}

#[tauri::command]
pub async fn prompt_settings(
    settings: State<'_, Settings>,
) -> Result<PromptSettingsAnswer, String> {
    Ok(settings.prompt_answer())
}

#[tauri::command]
pub async fn prompt_settings_save(
    store: State<'_, Settings>,
    settings: PromptSettings,
) -> Result<PromptSettingsAnswer, String> {
    store.save_prompts(settings)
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

    fn with_folder() -> (Settings, PathBuf) {
        let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join("settings.toml");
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
        assert_eq!(settings.answer().settings.font_size, 14);
        let saved = settings.save_terminal(large()).unwrap();
        assert_eq!(saved.settings, large());
        assert_eq!(saved.unreadable, Unreadable::default());
        assert_eq!(Settings::new(path.clone()).answer().settings, large());
        let document = read(&path).document;
        assert_eq!(document["later"].as_integer(), Some(1));
        assert_eq!(document[TERMINAL]["bell"].as_str(), Some("off"));
        remove(&path);
    }

    #[test]
    fn a_value_that_cannot_be_used_is_named_and_the_others_stay() {
        let (settings, path) =
            with_file("[terminal]\nfont_size = 900\nfont_family = 3\noption_as_meta = true\n");
        let answer = settings.answer();
        let expected = TerminalSettings {
            option_as_meta: true,
            ..TerminalSettings::default()
        };
        assert_eq!(answer.settings, expected);
        assert!(!answer.unreadable.file);
        assert_eq!(
            answer.unreadable.keys,
            vec![
                "terminal.font_family".to_owned(),
                "terminal.font_size".to_owned()
            ]
        );
        remove(&path);
    }

    #[test]
    fn a_non_boolean_option_is_named() {
        let (settings, path) = with_file("[terminal]\noption_as_meta = \"yes\"\n");
        let answer = settings.answer();
        assert_eq!(answer.settings, TerminalSettings::default());
        assert!(!answer.unreadable.file);
        assert_eq!(
            answer.unreadable.keys,
            vec!["terminal.option_as_meta".to_owned()]
        );
        remove(&path);
    }

    #[test]
    fn a_terminal_table_that_is_not_a_table_is_named() {
        let (settings, path) = with_file("terminal = 3\n");
        let answer = settings.answer();
        assert_eq!(answer.settings, TerminalSettings::default());
        assert!(!answer.unreadable.file);
        assert_eq!(answer.unreadable.keys, vec!["terminal".to_owned()]);
        remove(&path);
    }

    #[test]
    fn a_broken_file_is_reported_and_kept_until_a_setting_changes() {
        let (settings, path) = with_file("[terminal\nfont_size = 14\n");
        let answer = settings.answer();
        assert_eq!(answer.settings, TerminalSettings::default());
        assert!(answer.unreadable.file);
        assert!(answer.unreadable.keys.is_empty());
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "[terminal\nfont_size = 14\n"
        );
        let saved = settings.save_terminal(large()).unwrap();
        assert_eq!(saved.settings, large());
        assert_eq!(saved.unreadable, Unreadable::default());
        assert_eq!(settings.answer().settings, large());
        remove(&path);
    }

    #[test]
    fn a_missing_file_has_defaults_and_no_warning() {
        let (settings, path) = with_folder();
        let answer = settings.answer();
        assert_eq!(answer.settings, TerminalSettings::default());
        assert_eq!(answer.unreadable, Unreadable::default());
        assert!(!path.exists());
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

    fn startup(open_on: OpenOn) -> StartupSettings {
        StartupSettings { open_on }
    }

    #[test]
    fn startup_defaults_to_overview_and_round_trips_without_losing_other_tables() {
        let (settings, path) =
            with_file("later = 1\n[startup]\nnote = \"keep\"\n[terminal]\nfont_size = 14\n");
        assert_eq!(
            settings.startup_answer().settings,
            StartupSettings::default()
        );
        let wanted = startup(OpenOn::LastSession);
        let saved = settings.save_startup(wanted.clone()).unwrap();
        assert_eq!(saved.settings, wanted);
        assert_eq!(saved.unreadable, Unreadable::default());
        assert_eq!(
            Settings::new(path.clone()).startup_answer().settings,
            wanted
        );
        let document = read(&path).document;
        assert_eq!(document["later"].as_integer(), Some(1));
        assert_eq!(document[STARTUP]["note"].as_str(), Some("keep"));
        assert_eq!(document[TERMINAL]["font_size"].as_integer(), Some(14));
        settings.save_terminal(large()).unwrap();
        assert_eq!(
            Settings::new(path.clone()).startup_answer().settings,
            wanted
        );
        remove(&path);
    }

    #[test]
    fn an_open_on_value_that_cannot_be_used_is_named() {
        let (settings, path) = with_file("[startup]\nopen_on = \"somewhere\"\n");
        let answer = settings.startup_answer();
        assert_eq!(answer.settings, StartupSettings::default());
        assert!(!answer.unreadable.file);
        assert_eq!(answer.unreadable.keys, vec!["startup.open_on".to_owned()]);
        remove(&path);
    }

    #[test]
    fn prompt_cards_show_until_turned_off_and_the_rest_of_the_file_stays() {
        let (settings, path) =
            with_file("[prompts]\nnote = \"keep\"\n[terminal]\nfont_size = 14\n");
        assert_eq!(
            settings.prompt_answer().settings,
            PromptSettings { show_cards: true }
        );
        let off = PromptSettings { show_cards: false };
        settings.save_prompts(off.clone()).unwrap();
        let answer = Settings::new(path.clone()).prompt_answer();
        assert_eq!(answer.settings, off);
        assert_eq!(answer.unreadable, Unreadable::default());
        let document = read(&path).document;
        assert_eq!(document[PROMPTS]["note"].as_str(), Some("keep"));
        assert_eq!(document[TERMINAL]["font_size"].as_integer(), Some(14));
        remove(&path);
    }

    #[test]
    fn a_show_cards_value_that_cannot_be_used_is_named() {
        for (text, key) in [
            ("[prompts]\nshow_cards = \"yes\"\n", "prompts.show_cards"),
            ("prompts = 3\n", "prompts"),
        ] {
            let (settings, path) = with_file(text);
            let answer = settings.prompt_answer();
            assert_eq!(answer.settings, PromptSettings::default());
            assert_eq!(answer.unreadable.keys, vec![key.to_owned()]);
            remove(&path);
        }
    }

    #[test]
    fn a_startup_table_that_is_not_a_table_is_named() {
        let (settings, path) = with_file("startup = 3\n");
        let answer = settings.startup_answer();
        assert_eq!(answer.settings, StartupSettings::default());
        assert_eq!(answer.unreadable.keys, vec!["startup".to_owned()]);
        remove(&path);
    }
}
