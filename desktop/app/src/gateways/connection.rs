//! The connection to one gateway: its sign-in, its event stream and what is known of its sessions. Each
//! gateway has its own, so one that fails or waits never holds up another.

use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use devbox_client::model::{self, LinkEvent};
use devbox_client::{Auth, Error, Event, Gateway, Info, Secret, State, StreamStatus};
use serde::Serialize;
use tokio::sync::{broadcast, watch};
use tokio::task::{JoinHandle, spawn_blocking};
use tokio::time::{Instant, MissedTickBehavior, interval_at, sleep, sleep_until};
use url::Url;

use crate::attention::Key;

use super::file::{AuthKind, Saved};
use super::keychain::Keychain;
use super::problem::{NEEDED_VERSION, Problem};

/// The first failed attempts are "reconnecting", as when a gateway restarts. From this one it is offline.
const OFFLINE_FROM: u32 = 3;
const TERMINAL_FEATURE: &str = "terminal-uid";
/// How long an empty first list is doubted. A gateway that just started can send one before it knows its
/// sessions.
const EMPTY_LIST: Duration = match cfg!(test) {
    true => Duration::from_millis(200),
    false => Duration::from_secs(10),
};

/// How the connection is, for the page.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum Status {
    /// The system may be asking the user.
    OpeningKeychain,
    Connecting,
    Connected,
    Reconnecting,
    /// Still tried again. `since` is in epoch seconds.
    Offline {
        since: f64,
        problem: Problem,
    },
    /// Only a new token helps.
    SignInAgain {
        why: SignInReason,
    },
    /// The gateway needs an update to `needs`. Looked at again from time to time.
    TooOld {
        needs: &'static str,
    },
}

impl Status {
    /// Whether what is known of the sessions stays old until something changes. A short reconnect doesn't count.
    pub fn is_stale(&self) -> bool {
        matches!(
            self,
            Self::Offline { .. } | Self::SignInAgain { .. } | Self::TooOld { .. }
        )
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum SignInReason {
    /// The gateway refused the token.
    Unauthorized,
    /// The keychain has no token for this gateway.
    NoToken,
    /// The user refused, or there is no keychain.
    Keychain { reason: String },
    /// The token in the keychain can't be sent.
    Invalid { reason: String },
}

/// Where the token for a connection comes from.
pub enum Token {
    Keychain(Arc<dyn Keychain>),
    Given(Secret),
}

/// What is known of one gateway now.
struct Live {
    status: Status,
    /// Set once the token is known, and gone when the gateway refused it.
    client: Option<Gateway>,
    info: Option<Info>,
    sessions: State,
    /// Whether `sessions` is everything the gateway has now, so that a session that isn't there has ended.
    is_complete: bool,
    /// When the gateway was last connected, set as the connection is lost.
    last_seen: Option<f64>,
}

impl Live {
    /// Without the event stream nobody tells which sessions end.
    fn lose(&mut self, status: Status) {
        if self.status == Status::Connected {
            self.last_seen = Some(now());
        }
        self.status = status;
        self.is_complete = false;
    }
}

/// What a gateway's list says about one session.
#[derive(Clone, Debug, PartialEq)]
pub enum Listed {
    Here(model::Connection),
    /// It ended. A uid never comes back.
    Gone,
    /// The app doesn't have the whole list now.
    Unknown,
}

/// Where a connection tells the rest of the app.
#[derive(Clone)]
pub struct Signals {
    /// Hears of every change.
    pub changes: watch::Sender<()>,
    /// Hears of each session that the gateway says started to need the user.
    pub entered: broadcast::Sender<Key>,
    /// Hears of each link that waits for a viewer, with its id.
    pub announced: broadcast::Sender<(Key, String)>,
}

/// What a connection's task writes and everybody else reads. A new connection gets a new one, so that a task
/// which was replaced can't change what the new one says.
#[derive(Clone)]
struct Shared {
    live: Arc<Mutex<Live>>,
    /// The gateway's id.
    gateway: String,
    signals: Signals,
}

impl Shared {
    fn read(&self) -> MutexGuard<'_, Live> {
        self.live.lock().unwrap()
    }

    fn update(&self, change: impl FnOnce(&mut Live)) {
        change(&mut self.read());
        self.signals.changes.send_replace(());
    }

    /// An event names its session, which the app knows by uid.
    fn key(&self, name: &str) -> Option<Key> {
        let uid = self.read().sessions.by_name(name).map(|n| n.uid.clone());
        let uid = uid.filter(|uid| !uid.is_empty())?;
        let gateway = self.gateway.clone();
        Some(Key { gateway, uid })
    }

    fn entered(&self, name: &str) {
        if let Some(session) = self.key(name) {
            // Nobody listens in the tests and under the CSP check.
            let _ = self.signals.entered.send(session);
        }
    }

    /// A session that the app doesn't know yet lists the link in its node.
    fn announced(&self, link: LinkEvent) {
        if let Some(session) = self.key(&link.session) {
            let _ = self.signals.announced.send((session, link.id));
        }
    }

    fn set_status(&self, status: Status) {
        self.update(|live| live.status = status);
    }

    fn lose_track(&self, status: Status) {
        self.update(|live| live.lose(status));
    }

    fn sign_in_again(&self, why: SignInReason) {
        self.update(|live| {
            live.lose(Status::SignInAgain { why });
            live.client = None;
        });
    }
}

/// Dropping it closes the connection.
pub struct Connection {
    shared: Shared,
    task: JoinHandle<()>,
}

impl Drop for Connection {
    fn drop(&mut self) {
        self.task.abort();
    }
}

impl Connection {
    /// Connects in the background, so it must be called in a tokio runtime.
    /// The token is checked every `check`, because a stream that is open outlives its token.
    pub fn open(saved: &Saved, token: Token, check: Duration, signals: Signals) -> Self {
        let live = Live {
            status: first_status(saved.auth, &token),
            client: None,
            info: None,
            sessions: State::new(),
            is_complete: false,
            last_seen: None,
        };
        let shared = Shared {
            live: Arc::new(Mutex::new(live)),
            gateway: saved.id.clone(),
            signals,
        };
        let task = tokio::spawn(run(saved.clone(), token, check, shared.clone()));
        Self { shared, task }
    }

    pub fn status(&self) -> Status {
        self.shared.read().status.clone()
    }

    pub fn client(&self) -> Option<Gateway> {
        self.shared.read().client.clone()
    }

    pub fn last_seen(&self) -> Option<f64> {
        self.shared.read().last_seen
    }

    /// Whether the gateway has sent a full list, so a session missing from it has ended.
    pub fn is_complete(&self) -> bool {
        self.shared.read().is_complete
    }

    pub fn info(&self) -> Option<Info> {
        self.shared.read().info.clone()
    }

    pub fn with_sessions<T>(&self, read: impl FnOnce(&State) -> T) -> T {
        read(&self.shared.read().sessions)
    }

    /// Reads, at one moment, whether the sessions are old news, whether they are all there is, and the
    /// sessions themselves.
    pub fn watched<T>(&self, read: impl FnOnce(bool, bool, &State) -> T) -> T {
        let live = self.shared.read();
        read(live.status.is_stale(), live.is_complete, &live.sessions)
    }

    pub fn listed(&self, uid: &str) -> Listed {
        let live = self.shared.read();
        match live.sessions.get(uid) {
            _ if !live.is_complete => Listed::Unknown,
            Some(node) => Listed::Here(node.connection.clone()),
            None => Listed::Gone,
        }
    }
}

fn first_status(auth: AuthKind, token: &Token) -> Status {
    match (auth, token) {
        (AuthKind::Token, Token::Keychain(_)) => Status::OpeningKeychain,
        _ => Status::Connecting,
    }
}

/// A client for the gateway. Nothing is sent yet.
pub fn client(base_url: &Url, auth: Auth) -> Result<Gateway, Error> {
    Gateway::new(base_url.clone(), auth, env!("CARGO_PKG_VERSION"))
}

async fn run(saved: Saved, token: Token, check: Duration, shared: Shared) {
    let client = match sign_in(&saved, token).await {
        Ok(client) => client,
        Err(why) => return shared.sign_in_again(why),
    };
    shared.update(|live| {
        live.status = Status::Connecting;
        live.client = Some(client.clone());
    });
    loop {
        match follow(&client, check, &shared).await {
            End::Unauthorized => return shared.sign_in_again(SignInReason::Unauthorized),
            End::TooOld => {
                let needs = NEEDED_VERSION;
                shared.lose_track(Status::TooOld { needs });
                sleep(check).await;
            }
        }
    }
}

async fn sign_in(saved: &Saved, token: Token) -> Result<Gateway, SignInReason> {
    let auth = match (saved.auth, token) {
        (AuthKind::Proxy, _) => Auth::Proxy,
        (AuthKind::Token, Token::Given(secret)) => Auth::Token(secret),
        (AuthKind::Token, Token::Keychain(keychain)) => {
            Auth::Token(load(keychain, saved.id.clone()).await?)
        }
    };
    client(&saved.base_url, auth).map_err(|e| SignInReason::Invalid {
        reason: e.to_string(),
    })
}

async fn load(keychain: Arc<dyn Keychain>, id: String) -> Result<Secret, SignInReason> {
    let loaded = spawn_blocking(move || keychain.load(&id)).await;
    match loaded.unwrap_or_else(|e| Err(e.to_string())) {
        Ok(Some(token)) => Ok(Secret::new(token)),
        Ok(None) => Err(SignInReason::NoToken),
        Err(reason) => Err(SignInReason::Keychain { reason }),
    }
}

/// Why an event stream won't come back by itself.
enum End {
    Unauthorized,
    TooOld,
}

/// Follows the sessions until the gateway refuses.
async fn follow(client: &Gateway, check: Duration, shared: &Shared) -> End {
    let mut events = client.events();
    let mut doubt = Doubt::default();
    let mut outage = Outage::default();
    let mut checks = interval_at(Instant::now() + check, check);
    checks.set_missed_tick_behavior(MissedTickBehavior::Delay);
    loop {
        let event = tokio::select! {
            event = events.next() => event,
            _ = checks.tick() => {
                if !outage.is_on() && is_refused(client, shared).await {
                    return End::Unauthorized;
                }
                continue;
            }
            () = doubt.over() => {
                doubt = Doubt::default();
                shared.update(|live| live.is_complete = true);
                continue;
            }
        };
        match event {
            Some(Event::Connection(StreamStatus::Connected)) => {
                outage = Outage::default();
                shared.set_status(Status::Connected);
                if is_refused(client, shared).await {
                    return End::Unauthorized;
                }
            }
            Some(Event::Connection(StreamStatus::Reconnecting { attempt, error })) => {
                doubt = Doubt::default();
                shared.lose_track(outage.failed(attempt, error, now()));
            }
            Some(Event::Connection(StreamStatus::Unauthorized)) => return End::Unauthorized,
            Some(Event::Connection(StreamStatus::MissingFeature)) | None => return End::TooOld,
            Some(Event::Connection(_)) => {}
            Some(Event::Attention(entered)) => shared.entered(&entered.session),
            Some(Event::Link(link)) => shared.announced(link),
            Some(event) => {
                doubt.hear(&event);
                shared.update(|live| {
                    live.sessions.apply(&event);
                    live.is_complete = !doubt.is_on() && (live.is_complete || is_list(&event));
                });
            }
        }
    }
}

fn is_list(event: &Event) -> bool {
    matches!(event, Event::Snapshot { .. } | Event::Patch { .. })
}

/// An empty snapshot counts only once no session followed it for [`EMPTY_LIST`].
#[derive(Default)]
struct Doubt {
    until: Option<Instant>,
}

impl Doubt {
    fn is_on(&self) -> bool {
        self.until.is_some()
    }

    fn hear(&mut self, event: &Event) {
        match event {
            Event::Snapshot { nodes, .. } if nodes.is_empty() => {
                self.until = Some(Instant::now() + EMPTY_LIST);
            }
            event if is_list(event) => self.until = None,
            _ => {}
        }
    }

    /// Never comes while there is no doubt.
    async fn over(&self) {
        match self.until {
            Some(until) => sleep_until(until).await,
            None => std::future::pending().await,
        }
    }
}

/// Reads the gateway's info, which also tells whether the token still counts. Any other failure is for the
/// event stream to notice.
async fn is_refused(client: &Gateway, shared: &Shared) -> bool {
    match client.info().await {
        Ok(info) => {
            shared.update(|live| live.info = Some(info));
            false
        }
        Err(error) => error == Error::Unauthorized,
    }
}

/// The time without a connection, from its first failed attempt.
#[derive(Default)]
struct Outage {
    since: Option<f64>,
}

impl Outage {
    fn is_on(&self) -> bool {
        self.since.is_some()
    }

    fn failed(&mut self, attempt: u32, error: Error, now: f64) -> Status {
        let since = *self.since.get_or_insert(now);
        if attempt < OFFLINE_FROM {
            return Status::Reconnecting;
        }
        let problem = error.into();
        Status::Offline { since, problem }
    }
}

fn now() -> f64 {
    let since = SystemTime::now().duration_since(UNIX_EPOCH);
    since.unwrap_or_default().as_secs_f64()
}

/// The version to update to when a gateway that connects can't open terminals.
pub fn missing_for_terminals(info: &Info) -> Option<&'static str> {
    (!info.has(TERMINAL_FEATURE)).then_some(NEEDED_VERSION)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_outage_is_offline_from_the_third_failure_and_keeps_its_start() {
        let refused = || Error::Network {
            reason: "refused".to_owned(),
        };
        let mut outage = Outage::default();
        assert!(!outage.is_on());
        assert_eq!(outage.failed(1, refused(), 10.0), Status::Reconnecting);
        assert_eq!(outage.failed(2, refused(), 11.0), Status::Reconnecting);
        let problem = Problem::from(refused());
        let offline = Status::Offline {
            since: 10.0,
            problem,
        };
        assert_eq!(outage.failed(3, refused(), 13.0), offline);
        assert!(outage.is_on());
    }

    #[test]
    fn a_gateway_without_terminal_uid_needs_an_update() {
        let mut info = Info::default();
        assert_eq!(missing_for_terminals(&info), Some("0.32.89"));
        info.features.push("terminal-uid".to_owned());
        assert_eq!(missing_for_terminals(&info), None);
    }
}
