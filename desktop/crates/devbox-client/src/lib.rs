//! The typed client for a devbox gateway, with no GUI code, shared by the desktop app, the
//! `devbox-desktop` command and the tests. The contract is `docs/api.md` in the repository.
//!
//! Ask [`probe`] how an address signs in, and start with a [`Gateway`]. Call [`Gateway::info`] first and
//! hide what its `features` don't list.
//! Follow the sessions with [`Gateway::events`] and keep them in a [`State`].
//!
//! | Method | Route |
//! |---|---|
//! | [`Gateway::healthz`] | `GET /healthz` |
//! | [`Gateway::info`] | `GET /api/info` |
//! | [`Gateway::sessions`] | `GET /api/sessions` |
//! | [`Gateway::session`] | `GET /api/sessions/{name}` |
//! | [`Gateway::create`] | `POST /api/sessions` |
//! | [`Gateway::spawn`] | `POST /api/spawn` |
//! | [`Gateway::reconnect`] | `POST /api/sessions/{name}/reconnect` |
//! | [`Gateway::kill`] | `DELETE /api/sessions/{name}` |
//! | [`Gateway::attention`] | `POST /api/sessions/{name}/attention` |
//! | [`Gateway::ack`] | `POST /api/sessions/{name}/status/ack` |
//! | [`Gateway::answer`] | `POST /api/sessions/{name}/prompts/{prompt_id}/answer` |
//! | [`Gateway::input`] | `POST /api/sessions/{name}/input` |
//! | [`Gateway::send_message`] | `POST /api/sessions/{name}/messages` |
//! | [`Gateway::messages`] | `GET /api/sessions/{name}/messages` |
//! | [`Gateway::environments`] | `GET /api/environments` |
//! | [`Gateway::links`] | `GET /api/sessions/{name}/links` |
//! | [`Gateway::claim_link`] | `POST /api/sessions/{name}/links/claim` |
//! | [`Gateway::ack_link`] | `POST /api/sessions/{name}/links/ack` |
//! | [`Gateway::typing`] | `POST /api/sessions/{name}/typing` |
//! | [`Gateway::release_typing`] | `POST /api/sessions/{name}/typing/release` |
//! | [`Gateway::browser`] | `GET /api/browser` |
//! | [`Gateway::start_browser`] | `POST /api/browser` |
//! | [`Gateway::stop_browser`] | `DELETE /api/browser` |
//! | [`Gateway::open_port`] | `POST /api/sessions/{name}/ports/{port}/open` |
//! | [`Gateway::events`] | `GET /api/events` |
//! | [`Gateway::panel`] | the routes of [`PanelRequest`] below `/api/sessions/{name}` |
//! | [`Gateway::widget_scripts`] | `GET /api/widgets` |
//! | [`Gateway::default_widget_layouts`] | `GET /api/settings` |
//! | [`Gateway::viewers`] | `GET /api/viewers`, a websocket |
//! | [`Gateway::terminal`] | `/s/{uid}/ws`, a websocket |
//! | [`Gateway::screen`] | `/browser/websockify`, a websocket |
//!
//! - No call is tried again. The gateway may have acted on a request whose answer got lost.
//! - Redirects are never followed, because the token would go with them.
//! - Proxies from the environment are not used.
//! - Only the event stream and the viewers connect again by themselves. A terminal and a
//!   screen do not.
//! - The crate's `log` features compile `trace!` out of the whole program: the websocket library would trace
//!   the token and every key.
//! - Times are epoch seconds.

mod backoff;
mod error;
mod events;
mod gateway;
pub mod model;
mod panel;
mod probe;
mod relay;
mod rest;
mod screen;
mod socket;
mod sse;
mod state;
mod terminal;
#[cfg(test)]
mod testing;
mod viewers;

pub use backoff::Backoff;
pub use error::Error;
pub use events::{Event, Events, StreamStatus};
pub use gateway::{Auth, Gateway, Secret};
pub use model::{Info, Node, Session, ViewerStates, Viewing};
pub use panel::{PanelAnswer, PanelRequest};
pub use probe::{SignIn, probe};
pub use rest::{
    AttentionAction, LinkOutcome, NewMessage, NewSession, PromptAnswer, QuestionAnswer, Snooze,
    SpawnRequest,
};
pub use screen::{Screen, ScreenSender};
pub use state::State;
pub use terminal::{Terminal, TerminalEvent, TerminalSender};
pub use viewers::{Viewers, ViewersEvent};
