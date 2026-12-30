//! `[notifications]` in `settings.toml`: the quiet hours and the gateways that are off.

use serde::{Deserialize, Serialize};
use toml::{Table, Value};

pub const TABLE: &str = "notifications";
const DAY: u32 = 24 * 60;

#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NotificationSettings {
    /// `HH:MM` in local time. Quiet hours are on when both ends are set.
    pub quiet_from: String,
    pub quiet_to: String,
    /// The ids of the gateways with notifications off.
    pub muted: Vec<String>,
}

impl NotificationSettings {
    /// What can be used of the table, naming the keys that can't.
    pub fn from_table(table: &Table, unreadable: &mut Vec<String>) -> Self {
        Self {
            quiet_from: time(table, "quiet_from", unreadable),
            quiet_to: time(table, "quiet_to", unreadable),
            muted: ids(table, "muted", unreadable),
        }
    }

    pub fn write_to(&self, table: &mut Table) {
        table.insert("quiet_from".to_owned(), self.quiet_from.clone().into());
        table.insert("quiet_to".to_owned(), self.quiet_to.clone().into());
        table.insert("muted".to_owned(), self.muted.clone().into());
    }

    /// Whether both ends are a time or empty.
    pub fn is_valid(&self) -> bool {
        [&self.quiet_from, &self.quiet_to]
            .iter()
            .all(|text| text.is_empty() || minutes(text).is_some())
    }

    /// Whether MINUTE of the day is in the quiet hours, which may run past midnight.
    pub fn is_quiet(&self, minute: u32) -> bool {
        let (Some(from), Some(to)) = (minutes(&self.quiet_from), minutes(&self.quiet_to)) else {
            return false;
        };
        let since = |time: u32| (time + DAY - from) % DAY;
        since(minute) < since(to)
    }
}

fn minutes(text: &str) -> Option<u32> {
    let (hours, minutes) = text.split_once(':')?;
    let part = |text: &str, under: u32| {
        let plain = text.len() == 2 && text.bytes().all(|b| b.is_ascii_digit());
        let value: Option<u32> = text.parse().ok();
        value.filter(|value| plain && *value < under)
    };
    Some(part(hours, 24)? * 60 + part(minutes, 60)?)
}

fn key(name: &str) -> String {
    format!("{TABLE}.{name}")
}

fn time(table: &Table, name: &str, unreadable: &mut Vec<String>) -> String {
    match table.get(name) {
        None => String::new(),
        Some(Value::String(text)) if text.is_empty() || minutes(text).is_some() => text.clone(),
        Some(_) => {
            unreadable.push(key(name));
            String::new()
        }
    }
}

fn ids(table: &Table, name: &str, unreadable: &mut Vec<String>) -> Vec<String> {
    let Some(value) = table.get(name) else {
        return Vec::new();
    };
    let ids = value.as_array().and_then(|values| {
        let text = |value: &Value| value.as_str().map(str::to_owned);
        values.iter().map(text).collect()
    });
    ids.unwrap_or_else(|| {
        unreadable.push(key(name));
        Vec::new()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hours(from: &str, to: &str) -> NotificationSettings {
        NotificationSettings {
            quiet_from: from.to_owned(),
            quiet_to: to.to_owned(),
            muted: Vec::new(),
        }
    }

    #[test]
    fn quiet_hours_may_run_past_midnight() {
        let night = hours("22:00", "07:30");
        assert!(night.is_quiet(22 * 60));
        assert!(night.is_quiet(0));
        assert!(night.is_quiet(7 * 60 + 29));
        assert!(!night.is_quiet(7 * 60 + 30));
        assert!(!night.is_quiet(12 * 60));
        assert!(hours("09:00", "10:00").is_quiet(9 * 60 + 30));
        assert!(!hours("09:00", "10:00").is_quiet(10 * 60));
    }

    #[test]
    fn one_end_or_two_equal_ends_is_never_quiet() {
        assert!(!hours("22:00", "").is_quiet(23 * 60));
        assert!(!hours("08:00", "08:00").is_quiet(8 * 60));
    }

    #[test]
    fn what_cannot_be_used_is_named() {
        let table: Table =
            toml::from_str("quiet_from = \"25:00\"\nquiet_to = \"07:00\"\nmuted = [1]").unwrap();
        let mut unreadable = Vec::new();
        let settings = NotificationSettings::from_table(&table, &mut unreadable);
        assert_eq!(settings, hours("", "07:00"));
        assert_eq!(
            unreadable,
            ["notifications.quiet_from", "notifications.muted"]
        );
        assert!(!hours("9:00", "").is_valid());
        assert!(hours("", "07:00").is_valid());
    }
}
