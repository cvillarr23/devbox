//! The command line, and the method each command calls.

use clap::{Parser, Subcommand, ValueEnum};

use crate::client::App;
use crate::protocol::{
    Call, Failure, Nothing, Notice, Open, PaneId, Place, SessionFilter, SessionKey, Side, Split,
};
use crate::resolve;

/// Without a command it opens the app. With one it asks the app that is running.
#[derive(Debug, Parser)]
#[command(name = "devbox-desktop", version)]
pub struct Args {
    /// Print the app's answer as one line of JSON
    #[arg(long, global = true)]
    pub json: bool,
    #[command(subcommand)]
    pub command: Command,
}

#[derive(Debug, Subcommand)]
pub enum Command {
    /// The app itself
    #[command(subcommand)]
    System(System),
    /// The gateways in the app
    #[command(subcommand)]
    Gateway(Gateway),
    /// The sessions of its gateways
    #[command(subcommand)]
    Session(Session),
    /// The panes of its window
    #[command(subcommand)]
    Pane(Pane),
    /// Show a notification, unless it is in quiet hours or notifications are paused
    Notify {
        #[arg(long)]
        title: String,
        #[arg(long, default_value = "")]
        body: String,
    },
}

#[derive(Debug, Subcommand)]
pub enum System {
    /// Ask whether the app runs, and its version
    Ping,
    /// List the methods the app answers
    Capabilities,
}

#[derive(Debug, Subcommand)]
pub enum Gateway {
    /// List the gateways
    List,
}

#[derive(Debug, Subcommand)]
pub enum Session {
    /// List the sessions
    List {
        /// Only this gateway's: its name in the app, or its id
        #[arg(long)]
        gateway: Option<String>,
    },
    /// Open a session in a new tab or a split, and leave the keyboard where it is
    Open {
        #[command(flatten)]
        session: Named,
        /// Beside or below the focused pane, or in a new tab
        #[arg(long, value_enum, default_value_t = To::Tab)]
        split: To,
        /// Also go to it and bring the window forward
        #[arg(long)]
        focus: bool,
    },
    /// Go to a session and bring the window forward
    Focus {
        #[command(flatten)]
        session: Named,
    },
}

#[derive(Debug, Subcommand)]
pub enum Pane {
    /// List the panes
    List,
    /// Add an empty pane beside or below another
    Split {
        #[arg(long, value_enum)]
        to: Beside,
        /// The pane to split, by its id. The focused one without it
        #[arg(long)]
        pane: Option<String>,
    },
    /// Close a pane. Its session goes on
    Close {
        /// By its id
        #[arg(long)]
        pane: String,
    },
}

#[derive(Debug, clap::Args)]
pub struct Named {
    /// The gateway's name in the app, or its id
    #[arg(long)]
    gateway: String,
    /// The session's name, or its uid
    #[arg(long)]
    name: String,
}

#[derive(Clone, Copy, Debug, ValueEnum)]
pub enum To {
    Right,
    Down,
    Tab,
}

#[derive(Clone, Copy, Debug, ValueEnum)]
pub enum Beside {
    Right,
    Down,
}

impl From<To> for Place {
    fn from(to: To) -> Self {
        match to {
            To::Right => Self::Right,
            To::Down => Self::Down,
            To::Tab => Self::Tab,
        }
    }
}

impl From<Beside> for Side {
    fn from(to: Beside) -> Self {
        match to {
            Beside::Right => Self::Right,
            Beside::Down => Self::Down,
        }
    }
}

impl Named {
    /// The one session with this name now.
    fn key(&self, app: &mut App) -> Result<SessionKey, Failure> {
        let gateway = resolve::gateway(&app.gateways()?, &self.gateway)?;
        let uid = resolve::session(&app.sessions(&gateway)?, &self.name)?;
        Ok(SessionKey { gateway, uid })
    }
}

impl Command {
    /// The method to call. A name on the command line is looked up here, once: the app takes only ids.
    pub fn call(&self, app: &mut App) -> Result<Call, Failure> {
        Ok(match self {
            Self::System(System::Ping) => Call::Ping(Nothing {}),
            Self::System(System::Capabilities) => Call::Capabilities(Nothing {}),
            Self::Gateway(Gateway::List) => Call::Gateways(Nothing {}),
            Self::Session(Session::List { gateway }) => Call::Sessions(SessionFilter {
                gateway: match gateway {
                    Some(typed) => Some(resolve::gateway(&app.gateways()?, typed)?),
                    None => None,
                },
            }),
            Self::Session(Session::Open {
                session,
                split,
                focus,
            }) => {
                let SessionKey { gateway, uid } = session.key(app)?;
                Call::Open(Open {
                    gateway,
                    uid,
                    split: (*split).into(),
                    focus: *focus,
                })
            }
            Self::Session(Session::Focus { session }) => Call::Focus(session.key(app)?),
            Self::Pane(Pane::List) => Call::Panes(Nothing {}),
            Self::Pane(Pane::Split { to, pane }) => Call::Split(Split {
                pane: pane.clone(),
                to: (*to).into(),
            }),
            Self::Pane(Pane::Close { pane }) => Call::Close(PaneId { pane: pane.clone() }),
            Self::Notify { title, body } => Call::Notify(Notice {
                title: title.clone(),
                body: body.clone(),
            }),
        })
    }
}

#[cfg(test)]
mod tests {
    use clap::CommandFactory;

    use super::*;

    #[test]
    fn the_command_line_is_well_formed() {
        Args::command().debug_assert();
    }

    #[test]
    fn json_goes_before_or_after_the_command() {
        for line in [
            ["devbox-desktop", "--json", "gateway", "list"],
            ["devbox-desktop", "gateway", "list", "--json"],
        ] {
            assert!(Args::try_parse_from(line).unwrap().json);
        }
    }
}
