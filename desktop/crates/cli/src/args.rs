//! The command line, and the method each command calls.

use clap::{Parser, Subcommand};

use crate::client::App;
use crate::protocol::{Call, Failure, Nothing, Notice, SessionFilter};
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
    /// Show a notification, unless it is in quiet hours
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
