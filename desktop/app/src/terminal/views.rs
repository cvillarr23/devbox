//! Which terminals the window has, and which of them the user can see. Each gateway hears it, and says which
//! sessions a hidden terminal may connect to.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use devbox_client::model::{ViewerStates, Viewing};
use devbox_client::{Error, Gateway, Viewers, ViewersEvent};
use tokio::sync::watch;

use super::Session;
use crate::gateways::Gateways;

/// A gateway takes at most 16 from one window. The limit is for all gateways together, because each terminal
/// also keeps its screen in the page.
const MAX_PANES: usize = 16;

#[derive(Default)]
pub struct Board {
    panes: BTreeMap<u32, View>,
    /// By the gateway's id.
    windows: HashMap<String, Window>,
    /// Counts the times that a pane was shown or hidden, to know which was seen last.
    clock: u64,
    /// The user can see no pane while the window is closed, whatever the page says.
    window_closed: bool,
}

struct View {
    session: Session,
    shown: bool,
    last_seen: u64,
}

/// This window, as one gateway knows it.
struct Window {
    viewer: String,
    /// The names of the sessions that nobody else looked at for a while.
    free: BTreeSet<String>,
}

impl Board {
    fn tick(&mut self) -> u64 {
        self.clock += 1;
        self.clock
    }

    /// Takes away the pane that was shown least recently, if there is no room for another.
    fn make_room(&mut self) -> Option<u32> {
        if self.panes.len() < MAX_PANES {
            return None;
        }
        let oldest = self
            .panes
            .iter()
            .min_by_key(|(_, v)| (v.shown, v.last_seen));
        let id = *oldest?.0;
        self.panes.remove(&id);
        Some(id)
    }
}

#[derive(Clone, Default)]
pub struct Views(watch::Sender<Board>);

impl Views {
    /// Adds a pane that the user just opened. Gives the pane that had to go for it, if one had to.
    pub fn add(&self, pane: u32, session: Session) -> Option<u32> {
        let mut left_out = None;
        self.0.send_modify(|board| {
            left_out = board.make_room();
            let view = View {
                session,
                shown: true,
                last_seen: board.tick(),
            };
            board.panes.insert(pane, view);
        });
        left_out
    }

    pub fn remove(&self, pane: u32) {
        self.0
            .send_if_modified(|board| board.panes.remove(&pane).is_some());
    }

    pub fn clear(&self) {
        self.0.send_modify(|board| board.panes.clear());
    }

    pub fn show(&self, pane: u32, shown: bool) {
        self.0.send_if_modified(|board| {
            let now = board.tick();
            match board.panes.get_mut(&pane) {
                Some(view) if view.shown != shown => {
                    view.shown = shown;
                    view.last_seen = now;
                    true
                }
                _ => false,
            }
        });
    }

    pub fn changes(&self) -> watch::Receiver<Board> {
        self.0.subscribe()
    }

    #[cfg(any(target_os = "macos", test))]
    pub fn is_window_closed(&self) -> bool {
        self.0.borrow().window_closed
    }

    pub fn set_window_closed(&self, closed: bool) {
        self.0.send_if_modified(|board| {
            let changed = board.window_closed != closed;
            board.window_closed = closed;
            changed
        });
    }

    /// Whether the user can see the pane now.
    pub fn is_shown(&self, pane: u32) -> bool {
        let board = self.0.borrow();
        !board.window_closed && board.panes.get(&pane).is_some_and(|v| v.shown)
    }

    /// A hidden terminal must not take the session's size from another viewer, so it connects only when the
    /// gateway says that there is none.
    pub fn may_connect(&self, gateways: &Gateways, pane: u32, session: &Session) -> bool {
        self.is_shown(pane) || self.is_free(gateways, session)
    }

    fn is_free(&self, gateways: &Gateways, session: &Session) -> bool {
        let name = gateways.with_state(&session.gateway, |state| {
            state.get(&session.uid).map(|node| node.name.clone())
        });
        let Some(Some(name)) = name else {
            return false;
        };
        let board = self.0.borrow();
        let window = board.windows.get(&session.gateway);
        window.is_some_and(|w| w.free.contains(&name))
    }

    /// The viewer id for a gateway's terminals, or `None` when the gateway doesn't have viewers. The first
    /// call registers this window there.
    pub async fn viewer(
        &self,
        gateways: &Gateways,
        gateway: &str,
        client: &Gateway,
    ) -> Result<Option<String>, Error> {
        if let Some(viewer) = self.known_viewer(gateway) {
            return Ok(Some(viewer));
        }
        match client.viewers().await {
            Ok(viewers) => Ok(Some(self.register(gateways, gateway, viewers))),
            Err(Error::MissingFeature { .. }) => Ok(None),
            Err(error) => Err(error),
        }
    }

    fn known_viewer(&self, gateway: &str) -> Option<String> {
        let board = self.0.borrow();
        board.windows.get(gateway).map(|w| w.viewer.clone())
    }

    /// Two panes can come here at once. The second takes the window of the first and drops its own.
    fn register(&self, gateways: &Gateways, gateway: &str, viewers: Viewers) -> String {
        let viewer = viewers.id().to_owned();
        let added = self.0.send_if_modified(|board| {
            let is_new = !board.windows.contains_key(gateway);
            if is_new {
                let window = Window {
                    viewer: viewer.clone(),
                    free: BTreeSet::new(),
                };
                board.windows.insert(gateway.to_owned(), window);
            }
            is_new
        });
        if !added {
            return self.known_viewer(gateway).unwrap_or(viewer);
        }
        let task = follow(self.clone(), gateways.clone(), gateway.to_owned(), viewers);
        tokio::spawn(task);
        viewer
    }

    /// The gateway's sessions by the name they have now, and whether the user can see one. One that ended has
    /// no name any more. `None` when the gateway was removed.
    fn report(&self, gateways: &Gateways, gateway: &str) -> Option<BTreeMap<String, bool>> {
        let views = self.views_of(gateway);
        gateways.with_state(gateway, |state| {
            let mut report = BTreeMap::new();
            for (uid, shown) in &views {
                if let Some(node) = state.get(uid) {
                    *report.entry(node.name.clone()).or_default() |= shown;
                }
            }
            report
        })
    }

    /// The uid of each pane's session on this gateway, and whether the user can see the pane.
    fn views_of(&self, gateway: &str) -> Vec<(String, bool)> {
        let board = self.0.borrow();
        let views = board.panes.values();
        let own = views.filter(|v| v.session.gateway == gateway);
        let shown = |v: &View| v.shown && !board.window_closed;
        own.map(|v| (v.session.uid.clone(), shown(v))).collect()
    }

    fn set_free(&self, gateway: &str, free: BTreeSet<String>) {
        self.0
            .send_if_modified(|board| match board.windows.get_mut(gateway) {
                Some(window) if window.free != free => {
                    window.free = free;
                    true
                }
                _ => false,
            });
    }

    fn forget(&self, gateway: &str) {
        self.0.send_modify(|board| {
            board.windows.remove(gateway);
        });
    }
}

/// Tells a gateway what the window shows, and keeps what it says of the others. Ends when the gateway is
/// removed or refuses the token; the next terminal registers the window again.
async fn follow(views: Views, gateways: Gateways, gateway: String, mut viewers: Viewers) {
    let mut board = views.changes();
    let mut list = gateways.changes();
    let mut reported = None;
    while let Some(report) = views.report(&gateways, &gateway) {
        if reported.as_ref() != Some(&report) {
            let terminals: Vec<_> = report.iter().map(|(n, s)| (n.as_str(), *s)).collect();
            if viewers.report(&terminals).is_err() {
                break;
            }
            reported = Some(report);
        }
        tokio::select! {
            event = viewers.next() => match event {
                Some(ViewersEvent::States(states)) => views.set_free(&gateway, free(states)),
                // What the others do is unknown until it is back.
                Some(ViewersEvent::Reconnecting { .. }) => views.set_free(&gateway, BTreeSet::new()),
                Some(ViewersEvent::Unauthorized) | None => break,
                Some(_) => {}
            },
            _ = board.changed() => {}
            _ = list.changed() => {}
        }
    }
    views.forget(&gateway);
}

fn free(states: ViewerStates) -> BTreeSet<String> {
    let terminals = states.terminals.into_iter();
    let free = terminals.filter(|(_, viewing)| *viewing == Viewing::Free);
    free.map(|(name, _)| name).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn session() -> Session {
        Session {
            gateway: "g".to_owned(),
            uid: "u".to_owned(),
        }
    }

    #[test]
    fn the_pane_that_was_shown_least_recently_makes_room() {
        let views = Views::default();
        for pane in 1..=16 {
            assert_eq!(views.add(pane, session()), None);
            views.show(pane, false);
        }
        views.show(1, true);
        assert_eq!(views.add(17, session()), Some(2));
        views.show(1, false);
        assert_eq!(views.add(18, session()), Some(3));
        views.remove(5);
        assert_eq!(views.add(19, session()), None);
    }

    #[test]
    fn a_closed_window_shows_no_terminal_and_one_that_returns_shows_them_again() {
        let views = Views::default();
        views.add(1, session());
        views.add(2, session());
        views.show(2, false);
        views.set_window_closed(true);
        assert!(views.is_window_closed());
        let hidden = ("u".to_owned(), false);
        assert_eq!(views.views_of("g"), [hidden.clone(), hidden.clone()]);
        assert!(!views.is_shown(1));
        views.set_window_closed(false);
        assert_eq!(views.views_of("g"), [("u".to_owned(), true), hidden]);
        assert!(views.is_shown(1));
    }

    #[test]
    fn a_pane_on_screen_stays_even_when_others_were_seen_later() {
        let views = Views::default();
        for pane in 1..=16 {
            views.add(pane, session());
        }
        views.show(16, false);
        assert_eq!(views.add(17, session()), Some(16));
    }
}
