//! What tells the user while they work elsewhere: a notification when a session starts to need them,
//! and a badge with the number that do. The gateway alone says what needs the user.

#[cfg(target_os = "linux")]
mod linux;
#[cfg(target_os = "macos")]
mod macos;
mod quiet;
pub(crate) mod tracker;
pub(crate) mod words;

use std::sync::Mutex;
use std::time::Instant;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::broadcast::error::RecvError;
use tokio::time::sleep_until;

use crate::gateways::Gateways;
use crate::menu_bar;
use crate::settings::{Settings, Unreadable};

#[cfg(target_os = "linux")]
use linux::System;
#[cfg(target_os = "macos")]
use macos::System;
use quiet::NotificationSettings;
use tracker::{Note, Quiet, Tracker, count};

pub use tracker::{Key, Watched};

/// The page opens the session that comes with it.
const OPEN_EVENT: &str = "open-session";

/// Whether the system lets the app notify.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
// Linux has no permission to refuse.
#[cfg_attr(target_os = "linux", allow(dead_code))]
pub enum Permission {
    Granted,
    Denied,
    /// The user wasn't asked, or hasn't answered.
    Undecided,
    Unavailable {
        reason: String,
    },
}

pub struct Notifications {
    system: System,
    /// The session in the page's focused pane, or none while something else is on screen.
    focused: Mutex<Option<Key>>,
}

/// Follows the gateways for as long as the app runs. Call it on the main thread.
pub fn start(app: &AppHandle) {
    let handle = app.clone();
    let system = System::new(move |session| open(&handle, session));
    app.manage(Notifications {
        system,
        focused: Mutex::default(),
    });
    tauri::async_runtime::spawn(follow(app.clone()));
}

async fn follow(app: AppHandle) {
    let gateways = app.state::<Gateways>().inner().clone();
    let mut changes = gateways.changes();
    let mut entered = gateways.entered();
    let mut tracker = Tracker::default();
    let mut badge = 0;
    loop {
        let watched = gateways.watched();
        tracker.observe(&watched, Instant::now());
        show_badge(&app, count(&watched), &mut badge);
        tokio::select! {
            changed = changes.changed() => if changed.is_err() {
                return;
            },
            session = entered.recv() => match session {
                Ok(session) => tracker.entered(session, Instant::now()),
                Err(RecvError::Lagged(_)) => {}
                Err(RecvError::Closed) => return,
            },
            () = until(tracker.due()) => tell(&app, &mut tracker, &gateways.watched()),
        }
    }
}

/// Never comes while nothing is due.
async fn until(due: Option<Instant>) {
    match due {
        Some(due) => sleep_until(due.into()).await,
        None => std::future::pending().await,
    }
}

fn show_badge(app: &AppHandle, count: usize, shown: &mut usize) {
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    if count == *shown {
        return;
    }
    let number = (count > 0).then_some(count as i64);
    match window.set_badge_count(number) {
        Ok(()) => *shown = count,
        Err(error) => eprintln!("The badge can't be set: {error}"),
    }
}

/// Sends what is due, unless the user looks at it or wants no notification now.
fn tell(app: &AppHandle, tracker: &mut Tracker, gateways: &[Watched]) {
    let notifications = app.state::<Notifications>();
    let settings = read(&app.state::<Settings>()).settings;
    let focused = notifications.on_screen(app);
    let quiet = Quiet {
        focused: focused.as_ref(),
        muted: &settings.muted,
        hours: settings.is_quiet(local_minute()),
        paused: menu_bar::is_paused(app),
    };
    if let Some(note) = tracker.flush(Instant::now(), gateways, &quiet) {
        notifications.show(&note);
    }
}

/// Shows a script's notice unless the user wants quiet or the system refuses, and says why it didn't.
pub async fn show_notice(app: &AppHandle, title: String, body: String) -> Result<(), String> {
    let settings = read(&app.state::<Settings>()).settings;
    if settings.is_quiet(local_minute()) {
        return Err("quiet hours".to_owned());
    }
    let notifications = app.state::<Notifications>();
    allowed(notifications.system.permission().await)?;
    notifications.show(&Note {
        opens: None,
        title,
        body,
    });
    Ok(())
}

/// Why the system shows nothing.
fn allowed(permission: Permission) -> Result<(), String> {
    match permission {
        Permission::Granted => Ok(()),
        Permission::Denied => Err("the system doesn't allow the app's notifications".to_owned()),
        Permission::Undecided => Err("the user has not allowed notifications yet".to_owned()),
        Permission::Unavailable { reason } => Err(reason),
    }
}

impl Notifications {
    /// The session the user looks at now: the focused pane's, while the window has the focus.
    fn on_screen(&self, app: &AppHandle) -> Option<Key> {
        let window = app.get_webview_window("main")?;
        let focused = window.is_focused().unwrap_or(false);
        focused.then(|| self.focused.lock().unwrap().clone())?
    }

    fn show(&self, note: &Note) {
        self.system.show(note);
    }
}

/// A click on a notification or on a row of the menu bar item: the window comes forward, on SESSION when
/// there is one.
pub(crate) fn open(app: &AppHandle, session: Option<Key>) {
    menu_bar::show_window(app);
    if let Some(session) = session {
        let _ = app.emit(OPEN_EVENT, session);
    }
}

/// Brings the window forward. Each step is best effort: a desktop may refuse to move the focus.
pub fn raise(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// The minute of the day where the user is.
fn local_minute() -> u32 {
    // SAFETY: `time` takes null, and `localtime_r` writes only into `local`, for which zeros are valid.
    let local = unsafe {
        let now = libc::time(std::ptr::null_mut());
        let mut local: libc::tm = std::mem::zeroed();
        libc::localtime_r(&now, &mut local);
        local
    };
    (local.tm_hour * 60 + local.tm_min) as u32
}

/// The notification settings as the core read them.
#[derive(Clone, Debug, Serialize)]
pub struct NotificationAnswer {
    settings: NotificationSettings,
    unreadable: Unreadable,
}

fn read(store: &Settings) -> NotificationAnswer {
    let (table, unreadable) = store.table(quiet::TABLE);
    let mut keys = Vec::new();
    let settings = match table {
        Some(toml::Value::Table(table)) => NotificationSettings::from_table(&table, &mut keys),
        None => NotificationSettings::default(),
        Some(_) => {
            keys.push(quiet::TABLE.to_owned());
            NotificationSettings::default()
        }
    };
    NotificationAnswer {
        settings,
        unreadable: Unreadable::new(unreadable, keys),
    }
}

#[tauri::command]
pub async fn notification_settings(
    store: State<'_, Settings>,
) -> Result<NotificationAnswer, String> {
    Ok(read(&store))
}

#[tauri::command]
pub async fn notification_settings_save(
    store: State<'_, Settings>,
    settings: NotificationSettings,
) -> Result<NotificationAnswer, String> {
    if !settings.is_valid() {
        return Err("a quiet hour is written as HH:MM".to_owned());
    }
    store.change_table(quiet::TABLE, |table| settings.write_to(table))?;
    Ok(NotificationAnswer {
        settings,
        unreadable: Unreadable::default(),
    })
}

#[tauri::command]
pub async fn notification_permission(
    notifications: State<'_, Notifications>,
) -> Result<Permission, String> {
    Ok(notifications.system.permission().await)
}

/// The page says which session is in its focused pane.
#[tauri::command]
pub async fn attention_focus(
    notifications: State<'_, Notifications>,
    session: Option<Key>,
) -> Result<(), String> {
    *notifications.focused.lock().unwrap() = session;
    Ok(())
}
