//! The control socket, through which the user's own scripts read the app's sessions and notify the user.
//! `docs/control.md` describes it and `devbox_desktop_cli` holds the protocol and the command.
//!
//! An agent runs as the user too, so it can reach the socket. Nothing here may let it act as the user: the
//! methods get a [`Catalog`] to read, never `Gateways`, which can answer prompts and send messages.

mod methods;
pub mod page;
mod server;
#[cfg(test)]
pub mod tests;

use std::sync::Arc;

use devbox_desktop_cli::path;
use devbox_desktop_cli::protocol::Call;
use tauri::async_runtime::{block_on, spawn};
use tauri::{AppHandle, Manager};

use crate::attention::show_notice;
use crate::gateways::Gateways;
use crate::menu_bar;

use methods::{Methods, Notifier, Shown, Window};
use page::{Page, Replied};
use server::Server;

pub use methods::Catalog;

/// Answers for as long as the app runs. Without a socket the app works as before, and says why on stderr.
pub fn start(app: &AppHandle) {
    let gateways = app.state::<Gateways>().inner().clone();
    let desktop = Arc::new(Desktop(app.clone()));
    let methods = Methods::new(Arc::new(gateways), desktop.clone(), desktop);
    let opened = path::socket()
        .map_err(|failure| failure.message)
        .and_then(|socket| block_on(async { Server::open(&socket) }));
    match opened {
        Ok(server) => {
            spawn(server.run(Arc::new(methods)));
        }
        Err(reason) => eprintln!("No control socket: {reason}"),
    }
}

/// The system's notifications, and the app's window.
struct Desktop(AppHandle);

impl Notifier for Desktop {
    fn show(&self, title: String, body: String) -> Shown<'_> {
        Box::pin(show_notice(&self.0, title, body))
    }
}

impl Window for Desktop {
    fn ask(&self, call: &Call) -> Replied {
        self.0.state::<Page>().ask(call)
    }

    fn raise(&self) {
        menu_bar::show_window(&self.0);
    }
}
