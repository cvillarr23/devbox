//! The widgets panel: the dashboard's bundled widgets, about one session. The page opens a panel for a
//! session and then names only that panel, so no request of a widget can say which gateway or session it is
//! for. [`PanelRequest`] lists the routes that one may use.

mod settings;
#[cfg(test)]
mod tests;

use std::collections::VecDeque;
use std::sync::Mutex;

use devbox_client::{Gateway, PanelAnswer, PanelRequest};
use serde::Serialize;
use serde_json::Value;
use tauri::State;

use crate::attention::Key;
use crate::gateways::{Gateways, Problem};
use crate::settings::Settings;

use settings::{PanelSettings, PanelSettingsAnswer};

/// A panel that was left can still save a note, so a few stay open besides the one on screen.
const KEPT: usize = 8;

/// The panels that are open, the oldest first.
#[derive(Default)]
pub struct Panels(Mutex<Open>);

#[derive(Default)]
struct Open {
    last: u64,
    panels: VecDeque<(u64, Key)>,
}

impl Panels {
    fn add(&self, session: Key) -> u64 {
        let mut open = self.0.lock().unwrap();
        open.last += 1;
        let panel = open.last;
        open.panels.push_back((panel, session));
        while open.panels.len() > KEPT {
            open.panels.pop_front();
        }
        panel
    }

    fn session(&self, panel: u64) -> Result<Key, Problem> {
        let open = self.0.lock().unwrap();
        let session = open.panels.iter().find(|(id, _)| *id == panel);
        session
            .map(|(_, key)| key.clone())
            .ok_or_else(|| invalid("that panel is closed"))
    }

    /// A page that loads again has no panel open.
    pub fn close_all(&self) {
        self.0.lock().unwrap().panels.clear();
    }
}

/// What a panel needs to draw a session's widgets.
#[derive(Debug, Serialize)]
pub struct Opened {
    pub(crate) panel: u64,
    /// The names of the gateway's widget scripts. The panel runs its own copies of those it has.
    widgets: Vec<String>,
    meta: Value,
    /// The user's default layout for each level.
    layouts: Value,
}

/// The client of the session's gateway, and the name that the session has now.
fn named(gateways: &Gateways, session: &Key) -> Result<(Gateway, String), Problem> {
    gateways.named(&session.gateway, &session.uid)
}

pub(crate) async fn open(
    gateways: &Gateways,
    panels: &Panels,
    session: Key,
) -> Result<Opened, Problem> {
    let (gateway, name) = named(gateways, &session)?;
    let meta = request("GET", "/meta")?;
    let (meta, widgets, layouts) = tokio::try_join!(
        gateway.panel(&name, &meta, None),
        gateway.widget_scripts(),
        gateway.default_widget_layouts()
    )?;
    Ok(Opened {
        panel: panels.add(session),
        widgets,
        meta: meta_of(meta)?,
        layouts,
    })
}

fn meta_of(answer: PanelAnswer) -> Result<Value, Problem> {
    match answer.status {
        200 => Ok(answer.data),
        status => Err(Problem::Gateway {
            reason: format!("the session's settings can't be read ({status})"),
        }),
    }
}

pub(crate) async fn forward(
    gateways: &Gateways,
    panels: &Panels,
    panel: u64,
    method: &str,
    path: &str,
    body: Option<&Value>,
) -> Result<PanelAnswer, Problem> {
    let request = request(method, path)?;
    let (gateway, name) = named(gateways, &panels.session(panel)?)?;
    Ok(gateway.panel(&name, &request, body).await?)
}

fn request(method: &str, path: &str) -> Result<PanelRequest, Problem> {
    PanelRequest::parse(method, path).ok_or_else(|| invalid("no widget may ask that"))
}

fn invalid(reason: &str) -> Problem {
    Problem::Invalid {
        reason: reason.to_owned(),
    }
}

#[tauri::command]
pub async fn panel_open(
    gateways: State<'_, Gateways>,
    panels: State<'_, Panels>,
    session: Key,
) -> Result<Opened, Problem> {
    open(&gateways, &panels, session).await
}

#[tauri::command]
pub async fn panel_request(
    gateways: State<'_, Gateways>,
    panels: State<'_, Panels>,
    panel: u64,
    method: String,
    path: String,
    body: Option<Value>,
) -> Result<PanelAnswer, Problem> {
    forward(&gateways, &panels, panel, &method, &path, body.as_ref()).await
}

#[tauri::command]
pub async fn panel_settings(store: State<'_, Settings>) -> Result<PanelSettingsAnswer, String> {
    Ok(settings::read(&store))
}

#[tauri::command]
pub async fn panel_settings_save(
    store: State<'_, Settings>,
    settings: PanelSettings,
) -> Result<PanelSettingsAnswer, String> {
    settings::save(&store, settings)
}
