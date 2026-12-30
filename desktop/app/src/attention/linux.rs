//! Notifications through `org.freedesktop.Notifications`. The one action is `default`, which a server
//! takes as a click on the notification itself and draws no button for.

use std::collections::{HashMap, VecDeque};
use std::sync::Arc;

use futures_util::StreamExt;
use tokio::sync::mpsc;
use zbus::zvariant::Value;

use super::Permission;
use super::tracker::{Key, Note};

const CLICK: &str = "default";
/// As the installed `.desktop` file is named, so that the desktop shows the app's icon.
const APP: &str = "Devbox Desktop";
/// How many notifications still take a click. Older ones are long gone from the screen.
const KEPT: usize = 32;

#[zbus::proxy(
    interface = "org.freedesktop.Notifications",
    default_service = "org.freedesktop.Notifications",
    default_path = "/org/freedesktop/Notifications"
)]
trait Notifications {
    #[allow(clippy::too_many_arguments)]
    fn notify(
        &self,
        app_name: &str,
        replaces_id: u32,
        app_icon: &str,
        summary: &str,
        body: &str,
        actions: &[&str],
        hints: HashMap<&str, Value<'_>>,
        expire_timeout: i32,
    ) -> zbus::Result<u32>;

    fn get_server_information(&self) -> zbus::Result<(String, String, String, String)>;

    #[zbus(signal)]
    fn action_invoked(&self, id: u32, action_key: String) -> zbus::Result<()>;
}

type Clicked = Arc<dyn Fn(Option<Key>) + Send + Sync>;

pub struct System {
    notes: mpsc::UnboundedSender<Note>,
}

impl System {
    pub fn new(clicked: impl Fn(Option<Key>) + Send + Sync + 'static) -> Self {
        let (notes, queued) = mpsc::unbounded_channel();
        let clicked: Clicked = Arc::new(clicked);
        tauri::async_runtime::spawn(async move {
            if let Err(error) = serve(queued, clicked).await {
                eprintln!("Notifications are off: {error}");
            }
        });
        Self { notes }
    }

    pub fn show(&self, note: &Note) {
        let _ = self.notes.send(note.clone());
    }

    /// Linux asks the user for no permission: there is a notification service or there is none.
    pub async fn permission(&self) -> Permission {
        match server().await {
            Ok(()) => Permission::Granted,
            Err(error) => Permission::Unavailable {
                reason: format!("No notification service answers: {error}"),
            },
        }
    }
}

async fn connect() -> zbus::Result<NotificationsProxy<'static>> {
    let bus = zbus::Connection::session().await?;
    NotificationsProxy::new(&bus).await
}

async fn server() -> zbus::Result<()> {
    connect().await?.get_server_information().await?;
    Ok(())
}

/// Shows the notes and hears the clicks on them, over one connection, so that no click comes before
/// anybody listens.
async fn serve(mut notes: mpsc::UnboundedReceiver<Note>, clicked: Clicked) -> zbus::Result<()> {
    let proxy = connect().await?;
    let mut actions = proxy.receive_action_invoked().await?;
    let mut shown = VecDeque::new();
    loop {
        tokio::select! {
            note = notes.recv() => match note {
                Some(note) => show(&proxy, note, &mut shown).await,
                None => return Ok(()),
            },
            Some(action) = actions.next() => {
                if let Ok(action) = action.args() {
                    hear(*action.id(), &shown, &clicked);
                }
            }
        }
    }
}

async fn show(
    proxy: &NotificationsProxy<'_>,
    note: Note,
    shown: &mut VecDeque<(u32, Option<Key>)>,
) {
    let hints = HashMap::from([("desktop-entry", Value::from(APP))]);
    let body = escaped(&note.body);
    let actions = [CLICK, "Open"];
    let sent = proxy.notify(APP, 0, "", &note.title, &body, &actions, hints, -1);
    match sent.await {
        Ok(id) => {
            shown.push_back((id, note.opens));
            if shown.len() > KEPT {
                shown.pop_front();
            }
        }
        Err(error) => eprintln!("A notification failed: {error}"),
    }
}

/// Every app hears every click, so only an id of this app's counts.
fn hear(id: u32, shown: &VecDeque<(u32, Option<Key>)>, clicked: &Clicked) {
    if let Some((_, opens)) = shown.iter().find(|(own, _)| *own == id) {
        clicked(opens.clone());
    }
}

/// A server may read the body as markup.
fn escaped(text: &str) -> String {
    let text = text.replace('&', "&amp;");
    text.replace('<', "&lt;").replace('>', "&gt;")
}
