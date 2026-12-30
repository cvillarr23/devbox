//! What each method of the socket does.

use std::pin::Pin;
use std::sync::Arc;

use devbox_desktop_cli::protocol::{
    Answer, Call, Capabilities, Code, Failure, Gateway, Gateways, METHODS, Notice, Notified, Open,
    Request, Session, SessionFilter, Sessions, System, VERSION,
};
use serde::Serialize;
use serde_json::{Value, json};

use super::page::Replied;

const APP: &str = env!("CARGO_PKG_VERSION");

/// In characters. A desktop cuts longer ones anyway.
const MAX_TITLE: usize = 100;
const MAX_BODY: usize = 500;

/// Ends every notice, so that a script can't pass its words off as the app's.
const SIGNATURE: &str = "Sent by a script";

/// What a script may read. It can change nothing.
pub trait Catalog: Send + Sync {
    fn gateways(&self) -> Vec<Gateway>;
    fn sessions(&self) -> Vec<Session>;
}

/// Why a notice was not shown, or nothing when it was.
pub type Shown<'a> = Pin<Box<dyn Future<Output = Result<(), String>> + Send + 'a>>;

pub trait Notifier: Send + Sync {
    fn show(&self, title: String, body: String) -> Shown<'_>;
}

/// The page has the layout, so it answers what is about panes.
pub trait Window: Send + Sync {
    fn ask(&self, call: &Call) -> Replied;
    /// Brings the window forward.
    fn raise(&self);
}

pub struct Methods {
    catalog: Arc<dyn Catalog>,
    notifier: Arc<dyn Notifier>,
    window: Arc<dyn Window>,
}

impl Methods {
    pub fn new(
        catalog: Arc<dyn Catalog>,
        notifier: Arc<dyn Notifier>,
        window: Arc<dyn Window>,
    ) -> Self {
        Self {
            catalog,
            notifier,
            window,
        }
    }

    /// The answer to one line of the socket.
    pub async fn answer(&self, line: &[u8]) -> Answer {
        match serde_json::from_slice(line) {
            Ok(Request { id, method, params }) => {
                let outcome = match Call::read(&method, params) {
                    Ok(call) => self.call(call).await,
                    Err(failure) => Err(failure),
                };
                Answer::new(id, outcome)
            }
            Err(error) => {
                let failure = Failure::new(Code::BadRequest, format!("not a request: {error}"));
                Answer::new(Value::Null, Err(failure))
            }
        }
    }

    async fn call(&self, call: Call) -> Result<Value, Failure> {
        match call {
            Call::Ping(_) => Ok(ping()),
            Call::Capabilities(_) => Ok(capabilities()),
            Call::Gateways(_) => Ok(value(Gateways {
                gateways: self.catalog.gateways(),
            })),
            Call::Sessions(filter) => self.sessions(filter),
            Call::Notify(notice) => self.notify(notice).await,
            Call::Open(_) | Call::Focus(_) | Call::Panes(_) | Call::Split(_) | Call::Close(_) => {
                self.ask_window(&call).await
            }
        }
    }

    /// The window comes forward only for a session that is there.
    async fn ask_window(&self, call: &Call) -> Result<Value, Failure> {
        let result = self.window.ask(call).await?;
        if matches!(call, Call::Focus(_) | Call::Open(Open { focus: true, .. })) {
            self.window.raise();
        }
        Ok(result)
    }

    fn sessions(&self, filter: SessionFilter) -> Result<Value, Failure> {
        let mut sessions = self.catalog.sessions();
        if let Some(gateway) = filter.gateway {
            self.check_gateway(&gateway)?;
            sessions.retain(|session| session.gateway == gateway);
        }
        Ok(value(Sessions { sessions }))
    }

    /// An empty list would look like a gateway without sessions.
    fn check_gateway(&self, id: &str) -> Result<(), Failure> {
        let known = self.catalog.gateways().iter().any(|own| own.id == id);
        known.then_some(()).ok_or_else(|| {
            let message = format!("no gateway has the id {id:?}");
            Failure::new(Code::NotFound, message)
        })
    }

    async fn notify(&self, notice: Notice) -> Result<Value, Failure> {
        check_notice(&notice)?;
        let body = format!("{}\n{SIGNATURE}", notice.body.trim());
        let shown = self.notifier.show(notice.title, body.trim().to_owned());
        let reason = shown.await.err();
        Ok(value(Notified {
            shown: reason.is_none(),
            reason,
        }))
    }
}

fn ping() -> Value {
    value(System {
        app: APP.to_owned(),
        protocol: VERSION,
    })
}

fn capabilities() -> Value {
    value(Capabilities {
        app: APP.to_owned(),
        protocol: VERSION,
        methods: METHODS.iter().map(|&method| method.to_owned()).collect(),
    })
}

fn check_notice(notice: &Notice) -> Result<(), Failure> {
    let refuse = |message: String| Err(Failure::new(Code::BadRequest, message));
    if notice.title.trim().is_empty() {
        return refuse("a notice needs a title".to_owned());
    }
    for (name, text, limit) in [
        ("title", &notice.title, MAX_TITLE),
        ("body", &notice.body, MAX_BODY),
    ] {
        if text.chars().count() > limit {
            return refuse(format!("the {name} is longer than {limit} characters"));
        }
    }
    Ok(())
}

/// The protocol's results are plain data, which always become JSON.
fn value(result: impl Serialize) -> Value {
    json!(result)
}
