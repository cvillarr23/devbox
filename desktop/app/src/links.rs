//! The links that agents open with `devbox-open`. The gateway queues each one until a viewer claims it, so a
//! link opens in one place also while the dashboard shows the same session. The app claims it, checks its
//! address again and gives it to the user's browser. The page only shows what happened.

mod check;
#[cfg(not(target_os = "macos"))]
mod host_env;
mod opener;
mod settings;
#[cfg(test)]
mod tests;

use std::collections::HashSet;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use devbox_client::model::{Link, LinkStatus};
use devbox_client::{Error, Gateway, LinkOutcome};
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::broadcast::error::RecvError;
use tokio::sync::{Notify, watch};
use tokio::task::spawn_blocking;
use tokio::time::{sleep, timeout};
use url::Url;

use crate::attention::Key;
use crate::gateways::{Gateways, Problem};
use crate::settings::{Settings, Unreadable};

use opener::{Opener, SystemOpener};
use settings::{ClaimFor, LinkSettings};

/// The page shows the note that comes with it.
const NOTE_EVENT: &str = "agent-link";
/// How long to wait before a request that failed is sent again.
const RETRY: Duration = Duration::from_secs(5);
/// How long a link is left to the dashboard while the app's window isn't in use. A dashboard with the focus
/// looks every 1.5 seconds.
const HEAD_START: Duration = Duration::from_millis(2500);
/// How often the gateway is told what became of a link. It keeps a link for an hour.
const ACK_ATTEMPTS: usize = 6;
/// A browser that takes longer to start is reported as not opened.
const OPEN_LIMIT: Duration = Duration::from_secs(20);

/// What happened to one link, for the page.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Note {
    gateway: String,
    uid: String,
    /// The session's title.
    session: String,
    id: String,
    url: String,
    outcome: Outcome,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
enum Outcome {
    Opened,
    Failed {
        reason: String,
    },
    /// The app opens no such address, also not when the user asks.
    Refused,
}

impl Outcome {
    fn for_gateway(&self) -> LinkOutcome {
        match self {
            Self::Opened => LinkOutcome::Opened,
            Self::Failed { .. } | Self::Refused => LinkOutcome::Blocked,
        }
    }
}

/// Whose links the app claims.
#[derive(Default)]
struct Wanted {
    claim_for: ClaimFor,
    /// The sessions in a pane of any tab.
    in_panes: HashSet<Key>,
}

impl Wanted {
    fn has(&self, session: &Key) -> bool {
        match self.claim_for {
            ClaimFor::Panes => self.in_panes.contains(session),
            ClaimFor::All => true,
            ClaimFor::None => false,
        }
    }
}

/// How long the app waits, which is shorter in tests.
struct Pace {
    retry: Duration,
    head_start: Duration,
}

/// Cheap to clone; the clones are the same links.
#[derive(Clone)]
pub struct Links {
    inner: Arc<Inner>,
}

struct Inner {
    gateways: Gateways,
    /// Names this app to the gateways, which let only the viewer that claimed a link say what became of it.
    viewer: String,
    opener: Arc<dyn Opener>,
    tell: Box<dyn Fn(Note) + Send + Sync>,
    in_use: Box<dyn Fn() -> bool + Send + Sync>,
    pace: Pace,
    wanted: watch::Sender<Wanted>,
    /// The gateway and id of each link that was looked at, so that a node which still lists it opens nothing.
    seen: Mutex<HashSet<(String, String)>>,
    /// Hears when a link that couldn't be looked at may be tried again.
    released: Notify,
}

/// Follows the gateways for as long as the app runs.
pub fn start(app: &AppHandle) {
    let store = app.state::<Settings>();
    let handle = app.clone();
    let window = app.clone();
    let links = Links::new(
        app.state::<Gateways>().inner().clone(),
        settings::viewer(&store),
        read(&store).settings.claim_for,
        Arc::new(SystemOpener),
        move |note| {
            let _ = handle.emit(NOTE_EVENT, note);
        },
        move || has_focus(&window),
        Pace {
            retry: RETRY,
            head_start: HEAD_START,
        },
    );
    app.manage(links.clone());
    tauri::async_runtime::spawn(links.follow());
}

fn has_focus(app: &AppHandle) -> bool {
    let window = app.get_webview_window("main");
    window.is_some_and(|window| window.is_focused().unwrap_or(false))
}

impl Links {
    /// IN_USE says whether the app's window has the focus.
    fn new(
        gateways: Gateways,
        viewer: String,
        claim_for: ClaimFor,
        opener: Arc<dyn Opener>,
        tell: impl Fn(Note) + Send + Sync + 'static,
        in_use: impl Fn() -> bool + Send + Sync + 'static,
        pace: Pace,
    ) -> Self {
        let wanted = Wanted {
            claim_for,
            ..Wanted::default()
        };
        Self {
            inner: Arc::new(Inner {
                gateways,
                viewer,
                opener,
                tell: Box::new(tell),
                in_use: Box::new(in_use),
                pace,
                wanted: watch::Sender::new(wanted),
                seen: Mutex::default(),
                released: Notify::new(),
            }),
        }
    }

    async fn follow(self) {
        let mut changes = self.inner.gateways.changes();
        let mut announced = self.inner.gateways.announced();
        let mut wanted = self.inner.wanted.subscribe();
        loop {
            for (session, ids) in self.inner.gateways.waiting_links() {
                self.take(session, ids);
            }
            tokio::select! {
                changed = changes.changed() => if changed.is_err() {
                    return;
                },
                _ = wanted.changed() => {}
                () = self.inner.released.notified() => {}
                link = announced.recv() => match link {
                    Ok((session, id)) => self.take(session, vec![id]),
                    // The session's node lists the link too.
                    Err(RecvError::Lagged(_)) => {}
                    Err(RecvError::Closed) => return,
                },
            }
        }
    }

    /// The sessions that are in a pane now.
    fn show(&self, sessions: Vec<Key>) {
        let in_panes = sessions.into_iter().collect();
        self.inner.wanted.send_modify(|now| now.in_panes = in_panes);
    }

    fn claim_for(&self, claim_for: ClaimFor) {
        let change = |now: &mut Wanted| now.claim_for = claim_for;
        self.inner.wanted.send_modify(change);
    }

    /// Opens the links in a task of its own, so that a gateway which hangs holds up no other.
    fn take(&self, session: Key, ids: Vec<String>) {
        if !self.inner.wanted.borrow().has(&session) {
            return;
        }
        let new = self.unseen(&session, ids);
        if !new.is_empty() {
            tokio::spawn(self.clone().open_all(session, new));
        }
    }

    /// Those of IDS that nobody looked at, which count as seen from now on.
    fn unseen(&self, session: &Key, ids: Vec<String>) -> Vec<String> {
        let mut seen = self.seen();
        let is_new = |id: &String| seen.insert((session.gateway.clone(), id.clone()));
        ids.into_iter().filter(is_new).collect()
    }

    fn seen(&self) -> MutexGuard<'_, HashSet<(String, String)>> {
        self.inner.seen.lock().unwrap()
    }

    async fn open_all(self, session: Key, ids: Vec<String>) {
        self.let_others_first().await;
        let Ok(waiting) = self.waiting(&session).await else {
            return self.release(&session, ids).await;
        };
        for link in waiting.iter().filter(|link| ids.contains(&link.id)) {
            if can_claim(link)
                && let Some(note) = self.open(&session, link).await
            {
                (self.inner.tell)(note);
            }
        }
    }

    /// The user may be at a dashboard on another computer, and a link belongs where they are. A dashboard claims
    /// only while it has the focus, so without one the app opens the link after the wait.
    async fn let_others_first(&self) {
        if !(self.inner.in_use)() {
            sleep(self.inner.pace.head_start).await;
        }
    }

    async fn waiting(&self, session: &Key) -> Result<Vec<Link>, Problem> {
        let (gateway, name) = self.named(session)?;
        Ok(gateway.links(&name, &self.inner.viewer, true).await?)
    }

    fn named(&self, session: &Key) -> Result<(Gateway, String), Problem> {
        self.inner.gateways.named(&session.gateway, &session.uid)
    }

    /// Lets the links be looked at again after a while, when their session still lists them.
    async fn release(&self, session: &Key, ids: Vec<String>) {
        sleep(self.inner.pace.retry).await;
        let mut seen = self.seen();
        for id in ids {
            seen.remove(&(session.gateway.clone(), id));
        }
        drop(seen);
        self.inner.released.notify_one();
    }

    /// Claims the link and opens it, or `None` when another viewer has it.
    async fn open(&self, session: &Key, link: &Link) -> Option<Note> {
        let (gateway, name) = self.named(session).ok()?;
        let claimed = gateway.claim_link(&name, &link.id, &self.inner.viewer);
        match claimed.await {
            Ok(None) => None,
            Ok(Some(url)) => {
                let outcome = self.open_url(&url).await;
                self.tell_gateway(gateway, name, link.id.clone(), outcome.for_gateway())
                    .await;
                Some(self.note(session, &link.id, url, outcome))
            }
            // The gateway may have given the link to this app, so no other viewer opens it by itself.
            Err(error) => {
                let outcome = Outcome::Failed {
                    reason: error.to_string(),
                };
                Some(self.note(session, &link.id, link.url.clone(), outcome))
            }
        }
    }

    /// Opens a link that didn't open, or gives `None` when it is another viewer's now or was opened.
    async fn open_again(&self, session: &Key, id: &str) -> Result<Option<Note>, Problem> {
        let waiting = self.waiting(session).await?;
        match waiting.iter().find(|link| link.id == id) {
            Some(link) => Ok(self.open(session, link).await),
            None => Ok(None),
        }
    }

    async fn open_url(&self, url: &str) -> Outcome {
        let Some(url) = check::web_url(url) else {
            return Outcome::Refused;
        };
        match self.give_to_system(url).await {
            Ok(()) => Outcome::Opened,
            Err(why) => Outcome::Failed {
                reason: format!("The browser didn't start: {why}"),
            },
        }
    }

    async fn give_to_system(&self, url: Url) -> Result<(), String> {
        let opener = self.inner.opener.clone();
        let opening = spawn_blocking(move || opener.open(&url));
        match timeout(OPEN_LIMIT, opening).await {
            Ok(Ok(opened)) => opened,
            Ok(Err(error)) => Err(error.to_string()),
            Err(_) => Err("it took too long".to_owned()),
        }
    }

    /// Says what became of a link. When the gateway can't be reached that goes on in the background: the link
    /// was opened, and the user should see that now.
    async fn tell_gateway(&self, gateway: Gateway, name: String, id: String, outcome: LinkOutcome) {
        let viewer = self.inner.viewer.clone();
        let retry = self.inner.pace.retry;
        let first = gateway.ack_link(&name, &id, &viewer, outcome).await;
        if !is_worth_a_retry(&first) {
            return;
        }
        tokio::spawn(async move {
            for _ in 1..ACK_ATTEMPTS {
                sleep(retry).await;
                let again = gateway.ack_link(&name, &id, &viewer, outcome).await;
                if !is_worth_a_retry(&again) {
                    return;
                }
            }
        });
    }

    fn note(&self, session: &Key, id: &str, url: String, outcome: Outcome) -> Note {
        Note {
            gateway: session.gateway.clone(),
            uid: session.uid.clone(),
            session: self.title(session),
            id: id.to_owned(),
            url,
            outcome,
        }
    }

    fn title(&self, session: &Key) -> String {
        let title = |state: &devbox_client::State| {
            let node = state.get(&session.uid)?;
            let is_untitled = node.title.is_empty();
            Some(if is_untitled { &node.name } else { &node.title }.clone())
        };
        let gateways = &self.inner.gateways;
        let known = gateways.with_state(&session.gateway, title).flatten();
        known.unwrap_or_default()
    }
}

/// A link that was blocked waits for the user, also when this app could claim it again.
fn can_claim(link: &Link) -> bool {
    link.status == LinkStatus::Pending && link.can_claim
}

/// Whether the same request can still work: a token that is refused or an answer that says no stays so.
fn is_worth_a_retry(answer: &Result<(), Error>) -> bool {
    matches!(
        answer,
        Err(Error::Network { .. } | Error::Unavailable { .. } | Error::Api { status: 500.., .. })
    )
}

fn read(store: &Settings) -> LinkAnswer {
    let (table, unreadable) = store.table(settings::TABLE);
    let mut keys = Vec::new();
    LinkAnswer {
        settings: LinkSettings::from_value(table.as_ref(), &mut keys),
        unreadable: Unreadable::new(unreadable, keys),
    }
}

/// The link settings as the core read them.
#[derive(Clone, Debug, Serialize)]
pub struct LinkAnswer {
    settings: LinkSettings,
    unreadable: Unreadable,
}

/// The page says which sessions are in a pane.
#[tauri::command]
pub async fn links_shown(links: State<'_, Links>, sessions: Vec<Key>) -> Result<(), String> {
    links.show(sessions);
    Ok(())
}

/// Opens a link that didn't open. The page names it by its id, so it can't have another address opened.
#[tauri::command]
pub async fn link_open(
    links: State<'_, Links>,
    session: Key,
    id: String,
) -> Result<Option<Note>, Problem> {
    links.open_again(&session, &id).await
}

#[tauri::command]
pub async fn link_settings(store: State<'_, Settings>) -> Result<LinkAnswer, String> {
    Ok(read(&store))
}

#[tauri::command]
pub async fn link_settings_save(
    store: State<'_, Settings>,
    links: State<'_, Links>,
    settings: LinkSettings,
) -> Result<LinkAnswer, String> {
    store.change_table(settings::TABLE, |table| settings.write_to(table))?;
    links.claim_for(settings.claim_for);
    Ok(LinkAnswer {
        settings,
        unreadable: Unreadable::default(),
    })
}
