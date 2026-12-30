//! The gateways the user added. This is Tauri managed state: the rest of the app asks it for a gateway's
//! client and sessions by the gateway's id.

mod actions;
mod address;
pub mod commands;
mod connection;
mod file;
mod keychain;
mod listing;
mod problem;
mod start;
#[cfg(test)]
mod tests;

use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use devbox_client::{Auth, Error, Gateway, Info, Node, Secret, SignIn, State};
use serde::Serialize;
use tokio::sync::{broadcast, watch};
use tokio::task::{JoinHandle, spawn_blocking};
use url::Url;
use uuid::Uuid;

use crate::attention::{Key, Watched};

use connection::{Connection, Signals, Status, Token};
use file::{AuthKind, Saved};
use keychain::{Keychain, SystemKeychain};
use problem::NEEDED_VERSION;

pub use connection::Listed;
pub use file::replace;
pub use problem::Problem;

/// How often an open connection checks its token, and a gateway that is too old is looked at again.
const CHECK: Duration = Duration::from_secs(60);

/// How many sessions can start to need the user before the app has taken them.
const ENTERED: usize = 64;

/// How many links can come before the app has taken them.
const ANNOUNCED: usize = 64;

/// Cheap to clone; the clones are the same gateways.
#[derive(Clone)]
pub struct Gateways {
    inner: Arc<Inner>,
}

struct Inner {
    path: PathBuf,
    keychain: Arc<dyn Keychain>,
    check: Duration,
    changes: watch::Sender<()>,
    entered: broadcast::Sender<Key>,
    announced: broadcast::Sender<(Key, String)>,
    entries: Mutex<Vec<Entry>>,
    /// Why `gateways.toml` could not be read. It is never written then, so nothing in it gets lost.
    unreadable: Option<String>,
    watcher: Mutex<Option<Watcher>>,
    session_watcher: Mutex<Option<Watcher>>,
}

struct Entry {
    saved: Saved,
    connection: Connection,
    /// False when the keychain didn't take the token: it is then known for this run only.
    remembered: bool,
}

/// A gateway to add, as the user filled it in.
pub struct NewGateway {
    pub address: String,
    /// The address's host when it is empty.
    pub label: String,
    pub auth: AuthKind,
    pub token: String,
}

/// What [`probe`] found at an address.
#[derive(Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Found {
    /// What was typed, as an origin.
    address: Url,
    /// `token`, `proxy` or `access`.
    sign_in: &'static str,
    /// A token would be sent unencrypted.
    insecure: bool,
}

/// Everything the page shows about the gateways. It never holds a token.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Overview {
    gateways: Vec<View>,
    /// Why the list can't be read or changed.
    problem: Option<Problem>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
struct View {
    id: String,
    label: String,
    address: Url,
    auth: AuthKind,
    insecure: bool,
    remembered: bool,
    status: Status,
    version: Option<String>,
    /// False when the gateway shows prompts to a token but takes no answers from it.
    can_act: bool,
    /// The version to update to before terminals open.
    needs_update: Option<&'static str>,
    sessions: usize,
}

/// The sessions of one gateway, for the page's sidebar.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GatewaySessions {
    /// The gateway's id.
    gateway: String,
    label: String,
    /// Nothing about these sessions is news: the gateway is out of reach or refuses the app.
    stale: bool,
    /// When a gateway that was connected stopped telling about them, in epoch seconds.
    last_seen: Option<f64>,
    /// Whether the list is everything the gateway has now, so a missing session has ended.
    complete: bool,
    /// Whether the gateway takes this app's answers to prompts.
    can_act: bool,
    /// Whether the gateway has a browser of its own to show.
    browser: bool,
    /// Whether that browser can show the ports of a session.
    ports: bool,
    /// The nodes as the gateway sends them, by name.
    nodes: Vec<Node>,
}

/// Asks what is at an address. Nothing secret is sent.
pub async fn probe(typed: &str) -> Result<Found, Problem> {
    let address = address::parse(typed)?;
    let found = devbox_client::probe(address.clone(), env!("CARGO_PKG_VERSION")).await?;
    let sign_in = match found {
        SignIn::Token => "token",
        SignIn::Proxy => "proxy",
        // Any other way to sign in is one that this app doesn't know, like Access for now.
        _ => "access",
    };
    Ok(Found {
        insecure: address::is_insecure(&address),
        address,
        sign_in,
    })
}

impl Gateways {
    /// Reads the list and connects every gateway in the background, so it must be called in a tokio runtime.
    pub fn open(path: PathBuf) -> Self {
        Self::open_with(path, Arc::new(SystemKeychain::new()), CHECK)
    }

    fn open_with(path: PathBuf, keychain: Arc<dyn Keychain>, check: Duration) -> Self {
        let (saved, unreadable) = match file::read(&path) {
            Ok(saved) => (saved, None),
            Err(reason) => (Vec::new(), Some(reason)),
        };
        let gateways = Self {
            inner: Arc::new(Inner {
                path,
                keychain,
                check,
                changes: watch::Sender::new(()),
                entered: broadcast::Sender::new(ENTERED),
                announced: broadcast::Sender::new(ANNOUNCED),
                entries: Mutex::default(),
                unreadable,
                watcher: Mutex::default(),
                session_watcher: Mutex::default(),
            }),
        };
        for saved in saved {
            let token = Token::Keychain(gateways.inner.keychain.clone());
            let entry = gateways.connect(saved, token, true);
            gateways.entries().push(entry);
        }
        gateways
    }

    /// The client of a gateway, unless it is waiting for the keychain or for the user to sign in.
    pub fn client(&self, id: &str) -> Option<Gateway> {
        self.with_entry(id, |entry| entry.connection.client())?
    }

    /// Reads what is known of a gateway's sessions. They stay while it is offline.
    pub fn with_state<T>(&self, id: &str, read: impl FnOnce(&State) -> T) -> Option<T> {
        self.with_entry(id, |entry| entry.connection.with_sessions(read))
    }

    pub fn status(&self, id: &str) -> Option<Status> {
        self.with_entry(id, |entry| entry.connection.status())
    }

    /// What the gateway's list says about a session, or `None` when the gateway was removed.
    pub fn listed(&self, id: &str, uid: &str) -> Option<Listed> {
        self.with_entry(id, |entry| entry.connection.listed(uid))
    }

    /// Hears of every change to the list, to a status and to a session.
    pub fn changes(&self) -> watch::Receiver<()> {
        self.inner.changes.subscribe()
    }

    /// Hears of each session that a gateway says started to need the user.
    pub fn entered(&self) -> broadcast::Receiver<Key> {
        self.inner.entered.subscribe()
    }

    /// Hears of each link that an agent asked a viewer to open, by its session and id.
    pub fn announced(&self) -> broadcast::Receiver<(Key, String)> {
        self.inner.announced.subscribe()
    }

    /// The sessions with links that wait for a viewer, and the links' ids. A gateway out of reach has none.
    pub fn waiting_links(&self) -> Vec<(Key, Vec<String>)> {
        self.entries().iter().flat_map(waiting_links).collect()
    }

    /// Every gateway as the notifications and the badge see it.
    pub fn watched(&self) -> Vec<Watched> {
        self.entries().iter().map(watched).collect()
    }

    /// Checks the gateway, then keeps its token in the keychain and the rest in the file.
    async fn add(&self, new: NewGateway) -> Result<String, Problem> {
        let base_url = address::parse(&new.address)?;
        self.check_new(&base_url)?;
        let token = new.token.trim();
        check_sign_in(&base_url, new.auth, token).await?;
        let saved = Saved {
            id: Uuid::new_v4().to_string(),
            label: label(&new.label, &base_url),
            base_url,
            auth: new.auth,
        };
        let id = saved.id.clone();
        let remembered = match new.auth {
            AuthKind::Token => self.save_token(&id, token).await,
            AuthKind::Proxy => true,
        };
        let added = self.insert(saved, Token::Given(Secret::new(token)), remembered);
        if added.is_err() {
            let _ = self.delete_token(&id).await;
        }
        added.map(|()| id)
    }

    /// Takes a new token for a gateway in the list, and connects with it.
    async fn sign_in(&self, id: &str, token: &str) -> Result<(), Problem> {
        let token = token.trim();
        let saved = self.with_entry(id, |entry| entry.saved.clone());
        let saved = saved.ok_or(Problem::Removed)?;
        check_sign_in(&saved.base_url, saved.auth, token).await?;
        let remembered = self.save_token(id, token).await;
        let replaced = self.replace(saved, Token::Given(Secret::new(token)), remembered);
        if replaced.is_err() {
            // It was removed meanwhile, so nobody would ever delete the token that was just saved.
            let _ = self.delete_token(id).await;
        }
        replaced
    }

    /// Closes the connection first. The gateway is gone also when the keychain then refuses.
    async fn remove(&self, id: &str) -> Result<(), Problem> {
        let has_token = self.take(id)?;
        let deleted = self.delete_token(id).await;
        match deleted {
            Err(reason) if has_token => Err(Problem::TokenLeft { reason }),
            _ => Ok(()),
        }
    }

    /// Removes a gateway that has no token, so that a test elsewhere never reaches the user's keychain.
    #[cfg(test)]
    pub fn forget(&self, id: &str) {
        let has_token = self.take(id).unwrap();
        assert!(!has_token);
    }

    /// Gives `show` the gateways now and after every change, until it returns false. Only the last one that
    /// was given here is called.
    fn watch(&self, show: impl Fn(Overview) -> bool + Send + 'static) {
        let watcher = self.tell_changes(Self::overview, show);
        *self.inner.watcher.lock().unwrap() = Some(watcher);
    }

    /// Marks a session as seen. One that ended meanwhile is left alone.
    async fn ack(&self, id: &str, uid: &str) -> Result<(), Problem> {
        let name = self.with_state(id, |state| state.get(uid).map(|node| node.name.clone()));
        if let (Some(Some(name)), Some(client)) = (name, self.client(id)) {
            client.ack(&name).await?;
        }
        Ok(())
    }

    /// Like [`Self::watch`], for the sessions of every gateway.
    fn watch_sessions(&self, show: impl Fn(Vec<GatewaySessions>) -> bool + Send + 'static) {
        let watcher = self.tell_changes(Self::sessions, show);
        *self.inner.session_watcher.lock().unwrap() = Some(watcher);
    }

    fn tell_changes<T: Clone + PartialEq + Send + 'static>(
        &self,
        read: fn(&Self) -> T,
        show: impl Fn(T) -> bool + Send + 'static,
    ) -> Watcher {
        let gateways = self.clone();
        let mut changes = self.changes();
        let task = tokio::spawn(async move {
            let mut shown = None;
            loop {
                let now = read(&gateways);
                if shown.as_ref() != Some(&now) && !show(now.clone()) {
                    return;
                }
                shown = Some(now);
                if changes.changed().await.is_err() {
                    return;
                }
            }
        });
        Watcher(task)
    }

    /// In the order the gateways were added.
    fn sessions(&self) -> Vec<GatewaySessions> {
        self.entries().iter().map(gateway_sessions).collect()
    }

    fn overview(&self) -> Overview {
        Overview {
            gateways: self.entries().iter().map(view).collect(),
            problem: self.check_file().err(),
        }
    }

    fn entries(&self) -> MutexGuard<'_, Vec<Entry>> {
        self.inner.entries.lock().unwrap()
    }

    fn with_entry<T>(&self, id: &str, read: impl FnOnce(&Entry) -> T) -> Option<T> {
        self.entries().iter().find(|e| e.saved.id == id).map(read)
    }

    fn connect(&self, saved: Saved, token: Token, remembered: bool) -> Entry {
        let signals = Signals {
            changes: self.inner.changes.clone(),
            entered: self.inner.entered.clone(),
            announced: self.inner.announced.clone(),
        };
        Entry {
            connection: Connection::open(&saved, token, self.inner.check, signals),
            saved,
            remembered,
        }
    }

    /// Refuses what can't be added, before the gateway is asked.
    fn check_new(&self, base_url: &Url) -> Result<(), Problem> {
        self.check_file()?;
        check_address(&self.entries(), base_url)
    }

    fn check_file(&self) -> Result<(), Problem> {
        match self.inner.unreadable.clone() {
            Some(reason) => Err(Problem::File { reason }),
            None => Ok(()),
        }
    }

    /// Adds a gateway to the file and the list. The address is checked again, because the same one may have
    /// been added while this one was asked.
    fn insert(&self, saved: Saved, token: Token, remembered: bool) -> Result<(), Problem> {
        let mut entries = self.entries();
        check_address(&entries, &saved.base_url)?;
        let mut all: Vec<Saved> = entries.iter().map(|e| e.saved.clone()).collect();
        all.push(saved.clone());
        self.write(&all)?;
        entries.push(self.connect(saved, token, remembered));
        drop(entries);
        self.inner.changes.send_replace(());
        Ok(())
    }

    fn replace(&self, saved: Saved, token: Token, remembered: bool) -> Result<(), Problem> {
        let mut entries = self.entries();
        let entry = entries.iter_mut().find(|e| e.saved.id == saved.id);
        *entry.ok_or(Problem::Removed)? = self.connect(saved, token, remembered);
        drop(entries);
        self.inner.changes.send_replace(());
        Ok(())
    }

    /// Takes a gateway out of the file and the list, which closes its connection. True when the keychain has
    /// a token for it.
    fn take(&self, id: &str) -> Result<bool, Problem> {
        let mut entries = self.entries();
        let position = entries.iter().position(|e| e.saved.id == id);
        let position = position.ok_or(Problem::Removed)?;
        let others = entries.iter().filter(|e| e.saved.id != id);
        let others: Vec<Saved> = others.map(|e| e.saved.clone()).collect();
        self.write(&others)?;
        let entry = entries.remove(position);
        drop(entries);
        self.inner.changes.send_replace(());
        Ok(entry.saved.auth == AuthKind::Token && entry.remembered)
    }

    fn write(&self, gateways: &[Saved]) -> Result<(), Problem> {
        file::write(&self.inner.path, gateways).map_err(|reason| Problem::File { reason })
    }

    /// Whether the keychain took the token. Without one the token is known for this run only, and it is never
    /// written anywhere else.
    async fn save_token(&self, id: &str, token: &str) -> bool {
        let keychain = self.inner.keychain.clone();
        let (id, token) = (id.to_owned(), token.to_owned());
        let saved = spawn_blocking(move || keychain.save(&id, &token)).await;
        matches!(saved, Ok(Ok(())))
    }

    async fn delete_token(&self, id: &str) -> Result<(), String> {
        let keychain = self.inner.keychain.clone();
        let id = id.to_owned();
        let deleted = spawn_blocking(move || keychain.delete(&id)).await;
        deleted.unwrap_or_else(|e| Err(e.to_string()))
    }
}

/// Dropping it stops the task.
struct Watcher(JoinHandle<()>);

impl Drop for Watcher {
    fn drop(&mut self) {
        self.0.abort();
    }
}

fn check_address(entries: &[Entry], base_url: &Url) -> Result<(), Problem> {
    let same = entries.iter().find(|e| e.saved.base_url == *base_url);
    match same.map(|e| e.saved.label.clone()) {
        Some(label) => Err(Problem::AlreadyAdded { label }),
        None => Ok(()),
    }
}

/// Signs in once, so that a wrong token is refused before anything is kept.
async fn check_sign_in(base_url: &Url, auth: AuthKind, token: &str) -> Result<(), Problem> {
    let auth = match auth {
        AuthKind::Token => Auth::Token(Secret::new(token)),
        AuthKind::Proxy => Auth::Proxy,
    };
    let info = connection::client(base_url, auth)?.info().await;
    match info {
        // A gateway that is older than this route.
        Err(Error::NotFound { .. }) => Err(Problem::TooOld {
            needs: NEEDED_VERSION,
        }),
        Err(error) => Err(error.into()),
        Ok(_) => Ok(()),
    }
}

fn label(typed: &str, base_url: &Url) -> String {
    match typed.trim() {
        "" => address::short_name(base_url),
        label => label.to_owned(),
    }
}

fn gateway_sessions(entry: &Entry) -> GatewaySessions {
    let Entry {
        saved, connection, ..
    } = entry;
    let info = connection.info();
    let has = |feature| info.as_ref().is_some_and(|info| info.has(feature));
    GatewaySessions {
        gateway: saved.id.clone(),
        label: saved.label.clone(),
        stale: connection.status().is_stale(),
        last_seen: connection.last_seen(),
        complete: connection.is_complete(),
        can_act: can_act(saved, info.as_ref()),
        browser: has("browser"),
        ports: has("browser") && has("ports"),
        nodes: connection.with_sessions(known_nodes),
    }
}

fn watched(entry: &Entry) -> Watched {
    let Entry {
        saved, connection, ..
    } = entry;
    connection.watched(|stale, complete, sessions| Watched {
        gateway: saved.id.clone(),
        label: saved.label.clone(),
        stale,
        complete,
        nodes: known_nodes(sessions),
    })
}

/// Each session of the gateway with the ids of its waiting links.
fn waiting_links(entry: &Entry) -> Vec<(Key, Vec<String>)> {
    let gateway = &entry.saved.id;
    let of_session = |node: &Node| {
        let session = Key {
            gateway: gateway.clone(),
            uid: node.uid.clone(),
        };
        (session, node.link_ids.clone())
    };
    let has_links = |node: &&Node| !node.uid.is_empty() && !node.link_ids.is_empty();
    entry.connection.watched(|stale, _, sessions| {
        let waiting = sessions.nodes().filter(|node| !stale && has_links(node));
        waiting.map(of_session).collect()
    })
}

/// By name. A session without a uid is left out: the app knows a session only by its uid.
fn known_nodes(sessions: &State) -> Vec<Node> {
    let known = sessions.nodes().filter(|node| !node.uid.is_empty());
    let mut nodes: Vec<Node> = known.cloned().collect();
    nodes.sort_by(|a, b| a.name.cmp(&b.name));
    nodes
}

/// False when the gateway takes answers only from people who sign in, and the app has a token.
fn can_act(saved: &Saved, info: Option<&Info>) -> bool {
    saved.auth == AuthKind::Proxy || info.is_none_or(|info| info.user_actions != "access-only")
}

fn view(entry: &Entry) -> View {
    let Entry {
        saved, connection, ..
    } = entry;
    let info = connection.info();
    View {
        id: saved.id.clone(),
        label: saved.label.clone(),
        address: saved.base_url.clone(),
        auth: saved.auth,
        insecure: saved.auth == AuthKind::Token && address::is_insecure(&saved.base_url),
        remembered: entry.remembered,
        status: connection.status(),
        can_act: can_act(saved, info.as_ref()),
        needs_update: info.as_ref().and_then(connection::missing_for_terminals),
        version: info.map(|i| i.version),
        sessions: connection.with_sessions(|sessions| sessions.nodes().count()),
    }
}
