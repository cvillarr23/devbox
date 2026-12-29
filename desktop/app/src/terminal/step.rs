//! What to do about a terminal that isn't connected.

use devbox_client::model::Connection;
use serde::Serialize;

use crate::gateways::{Listed, Problem};

/// How a terminal is, for the page.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum State {
    Connecting,
    /// Its output follows. `connection` counts from 1: every connection starts with a new screen.
    Open {
        connection: u32,
    },
    /// Tried again by itself. There is no problem when the gateway just closed the terminal.
    Retrying {
        problem: Option<Problem>,
    },
    /// Waits for the gateway, whose own status says why.
    GatewayAway,
    /// Waits for the session to connect.
    Starting,
    /// The session itself is not connected. The user can reconnect it.
    Disconnected,
    /// The last state: the session ended.
    Ended,
    /// The last state: the gateway was removed from the app.
    Removed,
}

#[derive(Debug, PartialEq)]
pub enum Step {
    Connect,
    /// Until something changes.
    Wait(State),
    /// For good.
    Stop(State),
}

/// Asked before every attempt. The gateway closes the terminal of a session that ended with the same code as
/// others, so only the list of sessions tells whether to connect again. `None` is a removed gateway.
pub fn next_step(listed: Option<Listed>) -> Step {
    match listed {
        None => Step::Stop(State::Removed),
        Some(Listed::Unknown) => Step::Wait(State::GatewayAway),
        Some(Listed::Gone) => Step::Stop(State::Ended),
        Some(Listed::Here(connection)) => step_for(&connection),
    }
}

fn step_for(connection: &Connection) -> Step {
    match connection {
        Connection::Starting => Step::Wait(State::Starting),
        Connection::Disconnected | Connection::Failed | Connection::Stopped => {
            Step::Wait(State::Disconnected)
        }
        // The gateway refuses a terminal it can't open, so a state that is new to this app is worth a try.
        Connection::Connected | Connection::Other(_) => Step::Connect,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_connected_session_is_connected_to() {
        let here = |connection| Some(Listed::Here(connection));
        let steps = [
            (None, Step::Stop(State::Removed)),
            (Some(Listed::Unknown), Step::Wait(State::GatewayAway)),
            (Some(Listed::Gone), Step::Stop(State::Ended)),
            (here(Connection::Starting), Step::Wait(State::Starting)),
            (
                here(Connection::Disconnected),
                Step::Wait(State::Disconnected),
            ),
            (here(Connection::Failed), Step::Wait(State::Disconnected)),
            (here(Connection::Stopped), Step::Wait(State::Disconnected)),
            (here(Connection::Connected), Step::Connect),
            (here(Connection::Other("new".to_owned())), Step::Connect),
        ];
        for (listed, step) in steps {
            assert_eq!(next_step(listed.clone()), step, "{listed:?}");
        }
    }
}
