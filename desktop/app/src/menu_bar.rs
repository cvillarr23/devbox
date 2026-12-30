//! The menu bar item, which lists the sessions that need the user, and the app that goes on while its
//! window is closed. The menu opens sessions; it never answers them.

#[cfg(any(target_os = "linux", test))]
mod icon;
mod model;

use std::panic::{self, AssertUnwindSafe};
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use tauri::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::{AppHandle, Builder, Manager, Window, WindowEvent, Wry};
use tokio::sync::Notify;
use tokio::time::sleep;

use crate::attention::{self, Key};
use crate::gateways::Gateways;
use crate::terminal::Terminals;
use model::{Pause, Queue, Row};

const WINDOW: &str = "main";
const OPEN_ID: &str = "menubar:open";
const PAUSE_ID: &str = "menubar:pause";
const QUIT_ID: &str = "menubar:quit";
/// Before the gateway's id, a slash and the session's uid.
const SESSION_ID: &str = "menubar:session:";
/// How stale an age or the pause's time left may get.
const TICK: Duration = Duration::from_secs(30);

#[derive(Default)]
struct MenuBar {
    pause: Mutex<Pause>,
    pause_changed: Notify,
}

/// What the menu shows now, to change its texts in place: a new menu closes one that is open.
struct Drawn {
    rows: Vec<Row>,
    pause: String,
    row_items: Vec<MenuItem<Wry>>,
    pause_item: MenuItem<Wry>,
}

/// A second launch only shows the window of the first. The CSP check must run beside an open app.
pub fn one_instance(builder: Builder<Wry>) -> Builder<Wry> {
    #[cfg(debug_assertions)]
    if crate::csp_check::is_on() {
        return builder;
    }
    builder.plugin(tauri_plugin_single_instance::init(|app, _, _| {
        show_window(app)
    }))
}

/// Puts the item in the menu bar and keeps it up to date. Without one the app runs on, as on GNOME. Call it
/// on the main thread.
pub fn start(app: &AppHandle) {
    app.manage(MenuBar::default());
    // The indicator library is loaded when first used, and panics where it is missing.
    match panic::catch_unwind(AssertUnwindSafe(|| create(app))) {
        Ok(Ok(tray)) => {
            tauri::async_runtime::spawn(follow(app.clone(), tray));
        }
        Ok(Err(error)) => eprintln!("There is no menu bar item: {error}"),
        Err(_) => eprintln!("There is no menu bar item: its library could not be loaded"),
    }
}

/// Whether the user asked for no notifications for now.
pub fn is_paused(app: &AppHandle) -> bool {
    app.try_state::<MenuBar>().is_some_and(|bar| {
        let pause = bar.pause.lock().unwrap();
        pause.left(SystemTime::now()).is_some()
    })
}

/// Brings the window back, closed or not.
pub fn show_window(app: &AppHandle) {
    app.state::<Terminals>().set_window_closed(false);
    if let Some(window) = app.get_webview_window(WINDOW) {
        // Each is best effort: a desktop may refuse to move the focus.
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Closing the window only hides it: the connections, the notifications and the count go on.
pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if window.label() != WINDOW {
        return;
    }
    if let WindowEvent::CloseRequested { api, .. } = event {
        api.prevent_close();
        close_window(window);
    }
}

#[tauri::command]
pub async fn app_quit(app: AppHandle) {
    app.exit(0);
}

fn close_window(window: &Window) {
    window.state::<Terminals>().set_window_closed(true);
    #[cfg(target_os = "macos")]
    if window.is_fullscreen().unwrap_or(false) {
        return hide_after_full_screen(window.clone());
    }
    hide(window);
}

fn hide(window: &Window) {
    if let Err(error) = window.hide() {
        eprintln!("The window can't be closed: {error}");
    }
}

/// A window that is hidden in full screen leaves a black screen behind, and leaving it takes a moment.
#[cfg(target_os = "macos")]
fn hide_after_full_screen(window: Window) {
    let _ = window.set_fullscreen(false);
    tauri::async_runtime::spawn(async move {
        sleep(Duration::from_secs(1)).await;
        hide_if_still_closed(&window);
    });
}

/// The user may have brought the window back while it was leaving full screen.
#[cfg(target_os = "macos")]
fn hide_if_still_closed(window: &Window) {
    if window.state::<Terminals>().is_window_closed() {
        hide(window);
    }
}

fn create(app: &AppHandle) -> tauri::Result<TrayIcon> {
    let tray = TrayIconBuilder::new()
        .tooltip("Devbox Desktop")
        .on_menu_event(on_menu_event);
    #[cfg(target_os = "macos")]
    let tray = tray.icon_templated(tauri::include_image!("icons/tray-template.png"));
    #[cfg(target_os = "linux")]
    let tray = tray.icon(tauri::include_image!("icons/32x32.png"));
    tray.build(app)
}

/// Every menu of the app comes here, so ids of other menus are left alone.
fn on_menu_event(app: &AppHandle, event: MenuEvent) {
    match event.id().as_ref() {
        OPEN_ID => attention::open(app, None),
        PAUSE_ID => toggle_pause(app),
        QUIT_ID => app.exit(0),
        id => {
            if let Some(session) = session_of(id) {
                attention::open(app, Some(session));
            }
        }
    }
}

fn toggle_pause(app: &AppHandle) {
    let bar = app.state::<MenuBar>();
    bar.pause.lock().unwrap().toggle(SystemTime::now());
    bar.pause_changed.notify_one();
}

async fn follow(app: AppHandle, tray: TrayIcon) {
    let gateways = app.state::<Gateways>().inner().clone();
    let bar = app.state::<MenuBar>();
    let mut changes = gateways.changes();
    let mut queue = Queue::default();
    let mut drawn = None;
    loop {
        let rows = queue.rows(&gateways.watched(), unix_seconds());
        let pause = bar.pause.lock().unwrap().label(SystemTime::now());
        if let Err(error) = draw(&app, &tray, &mut drawn, rows, pause) {
            eprintln!("The menu bar item can't be updated: {error}");
        }
        tokio::select! {
            changed = changes.changed() => if changed.is_err() {
                return;
            },
            () = bar.pause_changed.notified() => {}
            () = sleep(TICK) => {}
        }
    }
}

fn unix_seconds() -> f64 {
    let since = SystemTime::now().duration_since(UNIX_EPOCH);
    since.map_or(0.0, |since| since.as_secs_f64())
}

fn draw(
    app: &AppHandle,
    tray: &TrayIcon,
    drawn: &mut Option<Drawn>,
    rows: Vec<Row>,
    pause: String,
) -> tauri::Result<()> {
    match drawn {
        Some(drawn) if drawn.lists(&rows) => drawn.retext(rows, pause),
        _ => {
            *drawn = Some(Drawn::new(app, tray, rows, pause)?);
            Ok(())
        }
    }
}

impl Drawn {
    fn new(app: &AppHandle, tray: &TrayIcon, rows: Vec<Row>, pause: String) -> tauri::Result<Self> {
        let menu = Menu::new(app)?;
        let mut row_items = Vec::new();
        for row in &rows {
            let item = item(app, &session_id(&row.key), &row.text)?;
            menu.append(&item)?;
            row_items.push(item);
        }
        if !rows.is_empty() {
            menu.append(&PredefinedMenuItem::separator(app)?)?;
        }
        let pause_item = item(app, PAUSE_ID, &pause)?;
        menu.append(&item(app, OPEN_ID, "Open Devbox Desktop")?)?;
        menu.append(&pause_item)?;
        menu.append(&PredefinedMenuItem::separator(app)?)?;
        menu.append(&item(app, QUIT_ID, "Quit")?)?;
        tray.set_menu(Some(menu))?;
        show_count(tray, rows.len())?;
        Ok(Self {
            rows,
            pause,
            row_items,
            pause_item,
        })
    }

    /// Whether these are the sessions of the menu, in its order.
    fn lists(&self, rows: &[Row]) -> bool {
        let keys = self.rows.iter().map(|row| &row.key);
        keys.eq(rows.iter().map(|row| &row.key))
    }

    fn retext(&mut self, rows: Vec<Row>, pause: String) -> tauri::Result<()> {
        for ((item, old), new) in self.row_items.iter().zip(&self.rows).zip(&rows) {
            if old.text != new.text {
                item.set_text(menu_text(&new.text))?;
            }
        }
        if self.pause != pause {
            self.pause_item.set_text(&pause)?;
        }
        self.rows = rows;
        self.pause = pause;
        Ok(())
    }
}

fn item(app: &AppHandle, id: &str, text: &str) -> tauri::Result<MenuItem<Wry>> {
    MenuItem::with_id(app, id, menu_text(text), true, None::<&str>)
}

/// A single `&` marks the next letter as the item's key.
fn menu_text(text: &str) -> String {
    text.replace('&', "&&")
}

/// The number beside the icon. At 0 there is the icon alone.
#[cfg(target_os = "macos")]
fn show_count(tray: &TrayIcon, count: usize) -> tauri::Result<()> {
    tray.set_title((count > 0).then(|| count.to_string()))
}

#[cfg(target_os = "linux")]
fn show_count(tray: &TrayIcon, count: usize) -> tauri::Result<()> {
    let plain = tauri::include_image!("icons/32x32.png");
    let (width, height) = (plain.width(), plain.height());
    let picture = icon::with_count(plain.rgba(), width, height, count);
    tray.set_icon(Some(tauri::image::Image::new_owned(picture, width, height)))
}

fn session_id(key: &Key) -> String {
    format!("{SESSION_ID}{}/{}", key.gateway, key.uid)
}

/// A gateway's id has no slash.
fn session_of(id: &str) -> Option<Key> {
    let (gateway, uid) = id.strip_prefix(SESSION_ID)?.split_once('/')?;
    Some(Key {
        gateway: gateway.to_owned(),
        uid: uid.to_owned(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_row_opens_its_own_session_and_other_ids_open_none() {
        let key = Key {
            gateway: "g".to_owned(),
            uid: "a/b".to_owned(),
        };
        assert_eq!(session_of(&session_id(&key)), Some(key));
        assert_eq!(session_of("settings"), None);
        assert_eq!(menu_text("R&D"), "R&&D");
    }
}
