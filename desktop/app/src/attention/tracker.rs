//! What to count and what to tell, from the sessions of every gateway and the gateways' `attention`
//! events. No clock, window or OS in here: the caller gives the time and what the user looks at.

use std::collections::{BTreeSet, HashMap};
use std::time::{Duration, Instant};

use devbox_client::Node;
use devbox_client::model::{Level, SessionState};
use serde::{Deserialize, Serialize};

use super::words;

/// How long the first entry waits for others, so that several become one notification.
const BATCH: Duration = Duration::from_secs(5);

/// A session, by its gateway and uid. A name can pass to another session.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Deserialize, Serialize)]
pub struct Key {
    pub gateway: String,
    pub uid: String,
}

/// One gateway as it is now.
#[derive(Clone, Debug)]
pub struct Watched {
    pub gateway: String,
    pub label: String,
    /// Out of reach or refusing the app: what is known of its sessions is old.
    pub stale: bool,
    /// Whether `nodes` is everything the gateway has now.
    pub complete: bool,
    pub nodes: Vec<Node>,
}

/// What the user looks at or silenced when a notification is due.
#[derive(Debug, Default)]
pub struct Quiet<'a> {
    /// The session in the focused pane of the focused window.
    pub focused: Option<&'a Key>,
    /// Gateways with notifications off.
    pub muted: &'a [String],
    /// Whether it is quiet hours.
    pub hours: bool,
    /// Whether the user paused notifications in the menu bar item.
    pub paused: bool,
}

/// One notification.
#[derive(Clone, Debug, PartialEq)]
pub struct Note {
    /// The session a click opens. A summary of several has none.
    pub opens: Option<Key>,
    pub title: String,
    pub body: String,
}

/// What the gateway says needs the user. A node without a level is judged by its state, as
/// `attentionOf` in the dashboard's `attention-model.js` does.
pub fn needs_user(node: &Node) -> bool {
    match &node.attention {
        Some(attention) if !matches!(attention.level, Level::Other(_)) => {
            attention.level == Level::Needs
        }
        _ => node.state == SessionState::Waiting,
    }
}

/// The number for the badge. Offline gateways don't count.
pub fn count(gateways: &[Watched]) -> usize {
    let live = gateways.iter().filter(|gateway| !gateway.stale);
    live.flat_map(|gateway| &gateway.nodes)
        .filter(|node| needs_user(node))
        .count()
}

#[derive(Default)]
struct Memory {
    /// Whether there was a complete list yet.
    listed: bool,
    /// Whether the list was lost since, so that events may have been missed.
    lost: bool,
    /// The uids at needs in the last complete list.
    waiting: BTreeSet<String>,
    /// The uids that were queued to be told, until they leave needs.
    told: BTreeSet<String>,
}

#[derive(Default)]
pub struct Tracker {
    gateways: HashMap<String, Memory>,
    pending: Vec<Key>,
    due: Option<Instant>,
}

impl Tracker {
    /// When [`Self::flush`] has something to do.
    pub fn due(&self) -> Option<Instant> {
        self.due
    }

    /// Takes the gateways as they are after a change. After a lost connection, whoever came to need
    /// the user meanwhile is queued, because the gateway sends no event again.
    pub fn observe(&mut self, gateways: &[Watched], now: Instant) {
        self.forget_removed(gateways);
        for gateway in gateways {
            let memory = self.gateways.entry(gateway.gateway.clone()).or_default();
            for uid in memory.take_in(gateway) {
                self.queue(&gateway.gateway, uid, now);
            }
        }
    }

    /// Takes an `attention` event: the session started to need the user.
    pub fn entered(&mut self, key: Key, now: Instant) {
        let memory = self.gateways.entry(key.gateway.clone()).or_default();
        if memory.told.insert(key.uid.clone()) {
            self.queue(&key.gateway, key.uid, now);
        }
    }

    /// The notification for what was queued, once it is due.
    pub fn flush(&mut self, now: Instant, gateways: &[Watched], quiet: &Quiet) -> Option<Note> {
        if self.due.is_none_or(|due| now < due) {
            return None;
        }
        self.due = None;
        let queued = std::mem::take(&mut self.pending);
        let worth: Vec<_> = queued
            .iter()
            .filter(|key| !quiet.hours && !quiet.paused && quiet.focused != Some(*key))
            .filter(|key| !quiet.muted.contains(&key.gateway))
            .filter_map(|key| still_waiting(key, gateways))
            .collect();
        match worth.as_slice() {
            [] => None,
            [(key, gateway, node)] => Some(words::one(key, &gateway.label, node)),
            several => {
                let labels = several.iter().map(|(_, gateway, _)| gateway.label.as_str());
                Some(words::several(several.len(), labels))
            }
        }
    }

    fn queue(&mut self, gateway: &str, uid: String, now: Instant) {
        let key = Key {
            gateway: gateway.to_owned(),
            uid,
        };
        if !self.pending.contains(&key) {
            self.pending.push(key);
            self.due.get_or_insert(now + BATCH);
        }
    }

    fn forget_removed(&mut self, gateways: &[Watched]) {
        let known = |id: &String| gateways.iter().any(|gateway| gateway.gateway == *id);
        self.gateways.retain(|id, _| known(id));
        self.pending.retain(|key| known(&key.gateway));
    }
}

impl Memory {
    /// Updates from a gateway, and gives the uids that started to need the user while it was lost.
    /// The first list is old news, and an incomplete one says nothing about who left.
    fn take_in(&mut self, gateway: &Watched) -> Vec<String> {
        if !gateway.complete {
            self.lost = self.listed;
            return Vec::new();
        }
        let waiting: BTreeSet<String> = gateway
            .nodes
            .iter()
            .filter(|node| needs_user(node))
            .map(|node| node.uid.clone())
            .collect();
        let missed: Vec<String> = match self.lost {
            true => waiting
                .iter()
                .filter(|uid| !self.waiting.contains(*uid) && !self.told.contains(*uid))
                .cloned()
                .collect(),
            false => Vec::new(),
        };
        self.told.retain(|uid| waiting.contains(uid));
        self.told.extend(missed.iter().cloned());
        self.waiting = waiting;
        self.listed = true;
        self.lost = false;
        missed
    }
}

/// The session of KEY with its gateway, if a live gateway still has it at needs.
fn still_waiting<'a>(
    key: &'a Key,
    gateways: &'a [Watched],
) -> Option<(&'a Key, &'a Watched, &'a Node)> {
    let gateway = gateways
        .iter()
        .find(|gateway| gateway.gateway == key.gateway && !gateway.stale)?;
    let node = gateway.nodes.iter().find(|node| node.uid == key.uid)?;
    needs_user(node).then_some((key, gateway, node))
}

#[cfg(test)]
mod tests {
    use devbox_client::model::Attention;

    use super::*;

    fn node(uid: &str, level: Level) -> Node {
        Node {
            name: uid.to_owned(),
            uid: uid.to_owned(),
            attention: Some(Attention {
                level,
                reason: "plan".to_owned(),
                ..Attention::default()
            }),
            ..Node::default()
        }
    }

    fn waiting(uid: &str) -> Node {
        node(uid, Level::Needs)
    }

    fn gateway(id: &str, nodes: &[Node]) -> Watched {
        Watched {
            gateway: id.to_owned(),
            label: format!("{id} label"),
            stale: false,
            complete: true,
            nodes: nodes.to_vec(),
        }
    }

    fn lost(mut gateway: Watched) -> Watched {
        gateway.complete = false;
        gateway
    }

    fn key(gateway: &str, uid: &str) -> Key {
        Key {
            gateway: gateway.to_owned(),
            uid: uid.to_owned(),
        }
    }

    /// Flushes long after anything queued is due.
    fn flush_quiet(tracker: &mut Tracker, gateways: &[Watched], quiet: &Quiet) -> Option<Note> {
        tracker.flush(Instant::now() + BATCH * 2, gateways, quiet)
    }

    fn flush(tracker: &mut Tracker, gateways: &[Watched]) -> Option<Note> {
        flush_quiet(tracker, gateways, &Quiet::default())
    }

    /// A tracker that saw these gateways once.
    fn launched(gateways: &[Watched]) -> Tracker {
        let mut tracker = Tracker::default();
        tracker.observe(gateways, Instant::now());
        tracker
    }

    #[test]
    fn one_entry_is_one_note_after_five_seconds_and_no_second_one() {
        let now = Instant::now();
        let mut tracker = launched(&[gateway("g", &[node("a", Level::OnTrack)])]);
        let gateways = [gateway("g", &[waiting("a")])];
        tracker.observe(&gateways, now);
        tracker.entered(key("g", "a"), now);
        assert_eq!(tracker.flush(now, &gateways, &Quiet::default()), None);
        assert_eq!(tracker.due(), Some(now + BATCH));
        let note = tracker.flush(now + BATCH, &gateways, &Quiet::default());
        assert_eq!(note.unwrap().opens, Some(key("g", "a")));
        tracker.entered(key("g", "a"), now);
        assert_eq!(flush(&mut tracker, &gateways), None);
    }

    #[test]
    fn a_session_that_left_needs_is_told_again_when_it_returns() {
        let gateways = [gateway("g", &[waiting("a")])];
        let mut tracker = launched(&gateways);
        tracker.entered(key("g", "a"), Instant::now());
        assert!(flush(&mut tracker, &gateways).is_some());
        tracker.observe(
            &[gateway("g", &[node("a", Level::OnTrack)])],
            Instant::now(),
        );
        tracker.observe(&gateways, Instant::now());
        tracker.entered(key("g", "a"), Instant::now());
        assert!(flush(&mut tracker, &gateways).is_some());
    }

    #[test]
    fn several_entries_become_one() {
        let gateways = [
            gateway("g", &[waiting("a"), waiting("b")]),
            gateway("h", &[waiting("c")]),
        ];
        let mut tracker = launched(&gateways);
        for (gateway, uid) in [("g", "a"), ("g", "b"), ("h", "c")] {
            tracker.entered(key(gateway, uid), Instant::now());
        }
        let note = flush(&mut tracker, &gateways).unwrap();
        assert_eq!(note.title, "3 sessions need you");
        assert_eq!(note.body, "g label, h label");
        assert_eq!(note.opens, None);
    }

    #[test]
    fn the_first_list_changes_the_badge_and_tells_nothing() {
        let gateways = [gateway("g", &[waiting("a"), waiting("b"), waiting("c")])];
        let mut tracker = Tracker::default();
        tracker.observe(&[lost(gateway("g", &[]))], Instant::now());
        tracker.observe(&gateways, Instant::now());
        assert_eq!(count(&gateways), 3);
        assert_eq!(tracker.due(), None);
    }

    #[test]
    fn after_a_lost_connection_only_newcomers_are_told_once() {
        let before = [gateway("g", &[waiting("a"), node("b", Level::OnTrack)])];
        let after = [gateway("g", &[waiting("a"), waiting("b")])];
        let mut tracker = launched(&before);
        tracker.observe(&[lost(before[0].clone())], Instant::now());
        tracker.observe(&after, Instant::now());
        // The gateway's own event for it may still come.
        tracker.entered(key("g", "b"), Instant::now());
        let note = flush(&mut tracker, &after).unwrap();
        assert_eq!(note.opens, Some(key("g", "b")));
        assert_eq!(flush(&mut tracker, &after), None);
    }

    #[test]
    fn done_counts_nothing_and_tells_nothing() {
        let gateways = [gateway("g", &[node("a", Level::Check)])];
        let mut tracker = launched(&gateways);
        tracker.observe(&[lost(gateways[0].clone())], Instant::now());
        tracker.observe(&gateways, Instant::now());
        assert_eq!(count(&gateways), 0);
        assert_eq!(tracker.due(), None);
    }

    #[test]
    fn nothing_for_the_focused_a_muted_gateway_quiet_hours_or_a_pause() {
        let gateways = [gateway("g", &[waiting("a")])];
        let focused = key("g", "a");
        let muted = ["g".to_owned()];
        let quiets = [
            Quiet {
                focused: Some(&focused),
                ..Quiet::default()
            },
            Quiet {
                muted: &muted,
                ..Quiet::default()
            },
            Quiet {
                hours: true,
                ..Quiet::default()
            },
            Quiet {
                paused: true,
                ..Quiet::default()
            },
        ];
        for quiet in &quiets {
            let mut tracker = launched(&gateways);
            tracker.entered(key("g", "a"), Instant::now());
            assert_eq!(flush_quiet(&mut tracker, &gateways, quiet), None);
            assert_eq!(count(&gateways), 1);
        }
    }

    #[test]
    fn a_prompt_answered_before_the_note_is_due_tells_nothing() {
        let mut tracker = launched(&[gateway("g", &[waiting("a")])]);
        tracker.entered(key("g", "a"), Instant::now());
        let answered = [gateway("g", &[node("a", Level::OnTrack)])];
        assert_eq!(flush(&mut tracker, &answered), None);
    }

    #[test]
    fn a_removed_gateway_is_forgotten() {
        let mut tracker = launched(&[gateway("g", &[waiting("a")])]);
        tracker.entered(key("g", "a"), Instant::now());
        tracker.observe(&[], Instant::now());
        assert_eq!(flush(&mut tracker, &[]), None);
    }

    #[test]
    fn the_badge_sums_the_gateways_and_leaves_out_offline_ones() {
        let mut offline = gateway("x", &[waiting("z")]);
        offline.stale = true;
        let gateways = [
            gateway("g", &[waiting("a"), waiting("b")]),
            gateway("h", &[waiting("c"), node("d", Level::Idle)]),
            offline,
        ];
        assert_eq!(count(&gateways), 3);
    }

    #[test]
    fn a_node_without_a_level_is_judged_by_its_state() {
        let waiting = Node {
            state: SessionState::Waiting,
            ..Node::default()
        };
        assert!(needs_user(&waiting));
        assert!(!needs_user(&Node::default()));
    }
}
