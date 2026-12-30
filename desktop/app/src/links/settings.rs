//! `[links]` in `settings.toml`: whose links the app opens, and the id it has as a viewer.

use serde::{Deserialize, Serialize};
use toml::{Table, Value};
use uuid::Uuid;

use crate::settings::Settings;

pub const TABLE: &str = "links";
const CLAIM_FOR: &str = "claim_for";
const VIEWER: &str = "viewer";

/// The sessions whose links the app opens.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ClaimFor {
    /// Those in a pane of any tab.
    #[default]
    Panes,
    All,
    /// Nobody's: the links stay for the dashboard.
    None,
}

impl ClaimFor {
    fn parse(value: &Value) -> Option<Self> {
        match value.as_str()? {
            "panes" => Some(Self::Panes),
            "all" => Some(Self::All),
            "none" => Some(Self::None),
            _ => None,
        }
    }

    fn as_str(self) -> &'static str {
        match self {
            Self::Panes => "panes",
            Self::All => "all",
            Self::None => "none",
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LinkSettings {
    pub claim_for: ClaimFor,
}

impl LinkSettings {
    /// What can be used of the table, naming in `unreadable` what can't.
    pub fn from_value(value: Option<&Value>, unreadable: &mut Vec<String>) -> Self {
        let table = match value {
            None => return Self::default(),
            Some(Value::Table(table)) => table,
            Some(_) => {
                unreadable.push(TABLE.to_owned());
                return Self::default();
            }
        };
        let claim_for = table.get(CLAIM_FOR).map(ClaimFor::parse);
        if claim_for == Some(None) {
            unreadable.push(format!("{TABLE}.{CLAIM_FOR}"));
        }
        Self {
            claim_for: claim_for.flatten().unwrap_or_default(),
        }
    }

    pub fn write_to(&self, table: &mut Table) {
        table.insert(CLAIM_FOR.to_owned(), self.claim_for.as_str().into());
    }
}

/// The id that the gateways know this app by, made on the first start. A file that can't be read or written
/// stays as it is, and the id is then for this run only.
pub fn viewer(store: &Settings) -> String {
    let (table, unreadable) = store.table(TABLE);
    let saved = table.as_ref().and_then(|table| table.get(VIEWER)?.as_str());
    if let Some(saved) = saved.filter(|saved| !saved.is_empty()) {
        return saved.to_owned();
    }
    let new = Uuid::new_v4().to_string();
    if !unreadable && !matches!(table, Some(ref value) if !value.is_table()) {
        let _ = store.change_table(TABLE, |table| {
            table.insert(VIEWER.to_owned(), new.clone().into());
        });
    }
    new
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::PathBuf;

    use super::*;

    struct File(PathBuf);

    impl File {
        fn with(text: &str) -> Self {
            let folder = std::env::temp_dir().join(format!("devbox-desktop-{}", Uuid::new_v4()));
            fs::create_dir(&folder).unwrap();
            fs::write(folder.join("settings.toml"), text).unwrap();
            Self(folder)
        }

        fn settings(&self) -> Settings {
            Settings::new(self.0.join("settings.toml"))
        }

        fn text(&self) -> String {
            fs::read_to_string(self.0.join("settings.toml")).unwrap()
        }
    }

    impl Drop for File {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn read(text: &str) -> (LinkSettings, Vec<String>) {
        let table: Table = toml::from_str(text).unwrap();
        let mut unreadable = Vec::new();
        let settings = LinkSettings::from_value(table.get(TABLE), &mut unreadable);
        (settings, unreadable)
    }

    #[test]
    fn the_app_keeps_its_id_and_the_rest_of_the_table() {
        let file = File::with("[links]\nclaim_for = \"all\"\n");
        let first = viewer(&file.settings());
        assert_eq!(viewer(&file.settings()), first);
        assert!(file.text().contains("claim_for = \"all\""));
    }

    #[test]
    fn a_file_that_cannot_be_read_stays_as_it_is() {
        for text in ["[links\n", "links = 3\n"] {
            let file = File::with(text);
            assert!(!viewer(&file.settings()).is_empty());
            assert_eq!(file.text(), text);
        }
    }

    #[test]
    fn a_setting_comes_back_and_one_that_cannot_be_used_is_named() {
        for claim_for in [ClaimFor::All, ClaimFor::None] {
            let chosen = LinkSettings { claim_for };
            let mut table = Table::new();
            chosen.write_to(&mut table);
            assert_eq!(read(&format!("[links]\n{table}")), (chosen, Vec::new()));
        }
        let panes = LinkSettings::default();
        assert_eq!(read(""), (panes.clone(), Vec::new()));
        let named = |key: &str| (panes.clone(), vec![key.to_owned()]);
        assert_eq!(read("links = 3"), named("links"));
        assert_eq!(read("[links]\nclaim_for = 1"), named("links.claim_for"));
    }
}
