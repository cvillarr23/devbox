//! `[widgets_panel]` in `settings.toml`: whether the panel shows, and whether it is folded to a strip.

use serde::{Deserialize, Serialize};
use toml::{Table, Value};

use crate::settings::{Settings, Unreadable};

const TABLE: &str = "widgets_panel";

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PanelSettings {
    pub show: bool,
    pub folded: bool,
}

impl Default for PanelSettings {
    fn default() -> Self {
        Self {
            show: true,
            folded: false,
        }
    }
}

impl PanelSettings {
    /// What can be used of the table, naming in `unreadable` what can't.
    fn from_value(value: Option<&Value>, unreadable: &mut Vec<String>) -> Self {
        let table = match value {
            None => return Self::default(),
            Some(Value::Table(table)) => table,
            Some(_) => {
                unreadable.push(TABLE.to_owned());
                return Self::default();
            }
        };
        let default = Self::default();
        Self {
            show: flag(table, "show", default.show, unreadable),
            folded: flag(table, "folded", default.folded, unreadable),
        }
    }

    fn write_to(&self, table: &mut Table) {
        table.insert("show".to_owned(), self.show.into());
        table.insert("folded".to_owned(), self.folded.into());
    }
}

fn flag(table: &Table, name: &str, default: bool, unreadable: &mut Vec<String>) -> bool {
    match table.get(name) {
        None => default,
        Some(Value::Boolean(value)) => *value,
        Some(_) => {
            unreadable.push(format!("{TABLE}.{name}"));
            default
        }
    }
}

/// The panel settings as the core read them.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct PanelSettingsAnswer {
    settings: PanelSettings,
    unreadable: Unreadable,
}

pub(super) fn read(store: &Settings) -> PanelSettingsAnswer {
    let (table, unreadable) = store.table(TABLE);
    let mut keys = Vec::new();
    PanelSettingsAnswer {
        settings: PanelSettings::from_value(table.as_ref(), &mut keys),
        unreadable: Unreadable::new(unreadable, keys),
    }
}

pub(super) fn save(
    store: &Settings,
    settings: PanelSettings,
) -> Result<PanelSettingsAnswer, String> {
    store.change_table(TABLE, |table| settings.write_to(table))?;
    Ok(PanelSettingsAnswer {
        settings,
        unreadable: Unreadable::default(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parsed(text: &str) -> (PanelSettings, Vec<String>) {
        let table: Table = toml::from_str(text).unwrap();
        let mut unreadable = Vec::new();
        let settings = PanelSettings::from_value(table.get(TABLE), &mut unreadable);
        (settings, unreadable)
    }

    #[test]
    fn the_panel_shows_unfolded_unless_the_file_says_otherwise() {
        let default = PanelSettings::default();
        assert_eq!(parsed(""), (default.clone(), Vec::new()));
        assert!(default.show && !default.folded);
        let chosen = PanelSettings {
            show: false,
            folded: true,
        };
        let mut table = Table::new();
        chosen.write_to(&mut table);
        let written = format!("[widgets_panel]\n{table}");
        assert_eq!(parsed(&written), (chosen, Vec::new()));
    }

    #[test]
    fn a_value_that_cannot_be_used_is_named() {
        let named = |key: &str| (PanelSettings::default(), vec![key.to_owned()]);
        assert_eq!(parsed("widgets_panel = 3"), named("widgets_panel"));
        let bad = "[widgets_panel]\nshow = \"no\"";
        assert_eq!(parsed(bad), named("widgets_panel.show"));
    }
}
