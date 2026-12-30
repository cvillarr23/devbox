//! What the menu shows: the rows of the sessions that need the user, and the pause. No clock, menu or
//! OS in here: the caller gives the time.

use std::collections::HashMap;
use std::time::{Duration, SystemTime};

use devbox_client::Node;

use crate::attention::tracker::{Key, Watched, needs_user};
use crate::attention::words::reason;

const PAUSE: Duration = Duration::from_secs(60 * 60);
/// A menu is as wide as its longest row, and a title can be a whole sentence.
const TITLE_CHARS: usize = 40;

/// One session that needs the user.
#[derive(Clone, Debug, PartialEq)]
pub struct Row {
    pub key: Key,
    pub text: String,
}

/// Since when each session needs the user. A time is kept until the session stops needing them, so a new
/// reason moves no row, as in the sidebar's `remember`.
#[derive(Default)]
pub struct Queue(HashMap<Key, f64>);

struct Waiting<'a> {
    key: Key,
    since: f64,
    label: &'a str,
    node: &'a Node,
}

impl Queue {
    /// The rows, the longest waiting first. NOW is in seconds since 1970.
    pub fn rows(&mut self, gateways: &[Watched], now: f64) -> Vec<Row> {
        self.remember(gateways);
        let queue = &*self;
        let mut waiting: Vec<_> = gateways
            .iter()
            .filter(|gateway| !gateway.stale)
            .flat_map(|gateway| queue.waiting_on(gateway))
            .collect();
        waiting.sort_by(|a, b| {
            let older = a.since.total_cmp(&b.since);
            older.then_with(|| a.node.name.cmp(&b.node.name))
        });
        waiting.into_iter().map(|one| row(one, now)).collect()
    }

    /// Also for offline gateways: their sessions keep their places for when they are back.
    fn remember(&mut self, gateways: &[Watched]) {
        let kept = std::mem::take(&mut self.0);
        for gateway in gateways {
            for node in gateway.nodes.iter().filter(|node| needs_user(node)) {
                let key = key_of(gateway, node);
                let since = kept.get(&key).copied().unwrap_or_else(|| began(node));
                self.0.insert(key, since);
            }
        }
    }

    fn waiting_on<'a>(&'a self, gateway: &'a Watched) -> impl Iterator<Item = Waiting<'a>> {
        let nodes = gateway.nodes.iter().filter(|node| needs_user(node));
        nodes.map(move |node| {
            let key = key_of(gateway, node);
            Waiting {
                since: self.0.get(&key).copied().unwrap_or(f64::INFINITY),
                key,
                label: &gateway.label,
                node,
            }
        })
    }
}

fn key_of(gateway: &Watched, node: &Node) -> Key {
    Key {
        gateway: gateway.gateway.clone(),
        uid: node.uid.clone(),
    }
}

/// A session with no time sorts last.
fn began(node: &Node) -> f64 {
    let since = node
        .attention
        .as_ref()
        .and_then(|attention| attention.since);
    since.filter(|since| *since > 0.0).unwrap_or(f64::INFINITY)
}

fn row(one: Waiting, now: f64) -> Row {
    let title = match one.node.title.is_empty() {
        true => &one.node.name,
        false => &one.node.title,
    };
    let age = age(one.since, now).map_or(String::new(), |age| format!(" · {age}"));
    Row {
        text: format!(
            "{} — {}{age} · {}",
            shortened(title),
            reason(one.node),
            one.label
        ),
        key: one.key,
    }
}

fn shortened(title: &str) -> String {
    match title.char_indices().nth(TITLE_CHARS) {
        Some((end, _)) => format!("{}…", title[..end].trim_end()),
        None => title.to_owned(),
    }
}

/// `12m`, `3h` or `2d`, as `shortAge` in the dashboard's `attention-model.js` writes it.
fn age(since: f64, now: f64) -> Option<String> {
    if !since.is_finite() {
        return None;
    }
    let seconds = (now - since).max(0.0) as u64;
    Some(match seconds {
        0..60 => "now".to_owned(),
        60..3600 => format!("{}m", seconds / 60),
        3600..86400 => format!("{}h", seconds / 3600),
        _ => format!("{}d", seconds / 86400),
    })
}

/// Holds notifications back for an hour. The end is a time of day, so that a sleep doesn't stretch it.
#[derive(Default)]
pub struct Pause(Option<SystemTime>);

impl Pause {
    /// What is left of it, or none while notifications come.
    pub fn left(&self, now: SystemTime) -> Option<Duration> {
        let left = self.0?.duration_since(now).ok()?;
        (!left.is_zero()).then_some(left)
    }

    /// Starts a pause, or ends the one that runs.
    pub fn toggle(&mut self, now: SystemTime) {
        self.0 = match self.left(now) {
            Some(_) => None,
            None => Some(now + PAUSE),
        };
    }

    /// What the button reads.
    pub fn label(&self, now: SystemTime) -> String {
        match self.left(now) {
            Some(left) => format!("Resume ({} min left)", left.as_secs().div_ceil(60)),
            None => "Pause for 1 hour".to_owned(),
        }
    }
}

#[cfg(test)]
mod tests {
    use devbox_client::model::{Attention, Level};

    use super::*;
    use crate::attention::tracker::count;

    const NOW: f64 = 1_000_000.0;

    fn node(uid: &str, level: Level, since: Option<f64>) -> Node {
        Node {
            name: uid.to_owned(),
            uid: uid.to_owned(),
            attention: Some(Attention {
                level,
                reason: "plan".to_owned(),
                since,
                ..Attention::default()
            }),
            ..Node::default()
        }
    }

    fn waiting(uid: &str, ago: f64) -> Node {
        node(uid, Level::Needs, Some(NOW - ago))
    }

    fn gateway(id: &str, nodes: &[Node]) -> Watched {
        Watched {
            gateway: id.to_owned(),
            label: id.to_uppercase(),
            stale: false,
            complete: true,
            nodes: nodes.to_vec(),
        }
    }

    fn texts(rows: &[Row]) -> Vec<&str> {
        rows.iter().map(|row| row.text.as_str()).collect()
    }

    #[test]
    fn the_longest_waiting_comes_first_over_all_gateways() {
        let gateways = [
            gateway(
                "work",
                &[waiting("b", 30.0), node("x", Level::Check, Some(1.0))],
            ),
            gateway(
                "home",
                &[waiting("a", 7200.0), node("c", Level::Needs, None)],
            ),
        ];
        let rows = Queue::default().rows(&gateways, NOW);
        assert_eq!(
            texts(&rows),
            [
                "a — plan to approve · 2h · HOME",
                "b — plan to approve · now · WORK",
                "c — plan to approve · HOME",
            ]
        );
    }

    #[test]
    fn an_offline_gateway_has_no_row_and_the_rows_are_the_count() {
        let mut offline = gateway("x", &[waiting("z", 60.0)]);
        offline.stale = true;
        let gateways = [gateway("g", &[waiting("a", 60.0)]), offline];
        let rows = Queue::default().rows(&gateways, NOW);
        assert_eq!(texts(&rows), ["a — plan to approve · 1m · G"]);
        assert_eq!(rows.len(), count(&gateways));
    }

    #[test]
    fn a_new_reason_moves_no_row_and_a_return_starts_again() {
        let mut queue = Queue::default();
        let first = [gateway("g", &[waiting("a", 600.0), waiting("b", 300.0)])];
        queue.rows(&first, NOW);
        let asked_again = [gateway("g", &[waiting("a", 1.0), waiting("b", 300.0)])];
        assert_eq!(queue.rows(&asked_again, NOW)[0].key.uid, "a");
        queue.rows(&[gateway("g", &[waiting("b", 300.0)])], NOW);
        assert_eq!(queue.rows(&asked_again, NOW)[0].key.uid, "b");
    }

    #[test]
    fn a_long_title_is_cut_between_characters() {
        let long = "é".repeat(TITLE_CHARS + 1);
        assert_eq!(shortened(&long), format!("{}…", "é".repeat(TITLE_CHARS)));
        assert_eq!(shortened("short"), "short");
    }

    #[test]
    fn a_pause_lasts_an_hour_and_ends_by_itself() {
        let start = SystemTime::UNIX_EPOCH;
        let minutes = |count: u64| start + Duration::from_secs(60 * count);
        let mut pause = Pause::default();
        assert_eq!(pause.label(start), "Pause for 1 hour");
        pause.toggle(start);
        assert_eq!(pause.label(start), "Resume (60 min left)");
        assert_eq!(pause.label(minutes(18)), "Resume (42 min left)");
        assert_eq!(pause.left(minutes(60)), None);
        assert_eq!(pause.label(minutes(61)), "Pause for 1 hour");
        pause.toggle(minutes(61));
        pause.toggle(minutes(62));
        assert_eq!(pause.left(minutes(62)), None);
    }
}
