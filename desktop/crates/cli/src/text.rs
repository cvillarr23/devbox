//! Answers for people. `--json` is for programs.

use serde::de::DeserializeOwned;
use serde_json::Value;

use crate::args::{Command, Gateway, Pane, Session, System};
use crate::protocol;

/// The answer to COMMAND. One that this command can't read, from a newer app, stays JSON.
pub fn text(command: &Command, result: &Value) -> String {
    let shown = match command {
        Command::System(System::Ping) => with(result, ping),
        Command::System(System::Capabilities) => with(result, capabilities),
        Command::Gateway(Gateway::List) => with(result, gateways),
        Command::Session(Session::List { .. }) => with(result, sessions),
        Command::Session(Session::Open { .. } | Session::Focus { .. }) => with(result, opened),
        Command::Pane(Pane::List) => with(result, panes),
        Command::Pane(Pane::Split { .. }) => with(result, added),
        Command::Pane(Pane::Close { .. }) => Some("Closed".to_owned()),
        Command::Notify { .. } => with(result, notified),
    };
    shown.unwrap_or_else(|| result.to_string())
}

fn with<T: DeserializeOwned>(result: &Value, show: fn(T) -> String) -> Option<String> {
    T::deserialize(result).ok().map(show)
}

fn ping(system: protocol::System) -> String {
    let protocol::System { app, protocol } = system;
    format!("Devbox Desktop {app}, protocol {protocol}")
}

fn capabilities(capabilities: protocol::Capabilities) -> String {
    capabilities.methods.join("\n")
}

fn gateways(answer: protocol::Gateways) -> String {
    let row = |gateway: &protocol::Gateway| {
        vec![
            gateway.label.clone(),
            gateway.status.clone(),
            gateway.version.clone().unwrap_or_default(),
            gateway.id.clone(),
        ]
    };
    let rows = answer.gateways.iter().map(row).collect();
    table(&["NAME", "STATUS", "VERSION", "ID"], rows)
}

fn sessions(answer: protocol::Sessions) -> String {
    let rows = answer.sessions.iter().map(session_row).collect();
    let heads = ["NAME", "STATE", "NEEDS", "BRANCH", "PR", "PROMPTS", "UID"];
    table(&heads, rows)
}

fn session_row(session: &protocol::Session) -> Vec<String> {
    let prs = session.prs.iter().map(|pr| pr.reference.clone());
    let kinds = session.prompts.iter().map(|prompt| prompt.kind.clone());
    let old = if session.stale { " (old)" } else { "" };
    vec![
        session.name.clone(),
        format!("{}{old}", session.state),
        session.reason.clone().unwrap_or_default(),
        session.branch.clone(),
        prs.collect::<Vec<_>>().join(" "),
        kinds.collect::<Vec<_>>().join(" "),
        session.uid.clone(),
    ]
}

fn opened(opened: protocol::Opened) -> String {
    let what = match opened.existing {
        true => "Already open",
        false => "Opened",
    };
    format!("{what} in {}", place(&opened.pane))
}

fn added(added: protocol::Added) -> String {
    format!("Added {}", place(&added.pane))
}

fn place(pane: &protocol::Pane) -> String {
    let hidden = if pane.on_screen {
        ""
    } else {
        ", which is not on screen"
    };
    format!("pane {}{hidden}", plain(&pane.id))
}

fn panes(answer: protocol::Panes) -> String {
    let yes = |is: bool| if is { "yes" } else { "" }.to_owned();
    let row = |pane: &protocol::Pane| {
        let title = pane.session.as_ref().map(|session| session.title.clone());
        vec![
            pane.id.clone(),
            pane.tab.clone(),
            yes(pane.focused),
            yes(pane.on_screen),
            title.unwrap_or_default(),
        ]
    };
    let rows = answer.panes.iter().map(row).collect();
    table(&["PANE", "TAB", "FOCUSED", "ON SCREEN", "SESSION"], rows)
}

fn notified(notified: protocol::Notified) -> String {
    match notified.reason {
        _ if notified.shown => "Sent".to_owned(),
        Some(reason) => format!("Not shown: {}", plain(&reason)),
        None => "Not shown".to_owned(),
    }
}

/// Columns as wide as their widest cell, with a dash for an empty one.
fn table(heads: &[&str], rows: Vec<Vec<String>>) -> String {
    let mut lines = vec![heads.iter().map(|head| (*head).to_owned()).collect()];
    lines.extend(rows.into_iter().map(cells));
    let width = |column: usize| {
        let cells = lines.iter().map(|line: &Vec<String>| &line[column]);
        cells.map(|cell| cell.chars().count()).max().unwrap_or(0)
    };
    let widths: Vec<usize> = (0..heads.len()).map(width).collect();
    let line = |cells: &Vec<String>| {
        let padded = cells.iter().zip(&widths);
        let padded = padded.map(|(cell, width)| format!("{cell:<width$}"));
        padded.collect::<Vec<_>>().join("  ").trim_end().to_owned()
    };
    lines.iter().map(line).collect::<Vec<_>>().join("\n")
}

fn cells(row: Vec<String>) -> Vec<String> {
    let cell = |text: String| match plain(&text) {
        empty if empty.is_empty() => "-".to_owned(),
        text => text,
    };
    row.into_iter().map(cell).collect()
}

/// A name or a branch comes from a gateway, and must not send the user's terminal control codes.
pub fn plain(text: &str) -> String {
    text.replace(char::is_control, " ")
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_list_is_a_table_without_control_codes() {
        let result = json!({"sessions": [{
            "gateway": "g1", "uid": "u1", "name": "billing", "title": "", "state": "waiting",
            "level": "needs", "reason": "plan", "branch": "feat/\u{1b}[31mx", "stale": true,
            "prs": [{"ref": "acme/shop#7", "url": "", "title": "", "state": "open", "draft": false}],
            "prompts": [{"id": "0-1", "type": "plan", "agent": "claude", "created_at": null}],
        }]});
        let command = Command::Session(Session::List { gateway: None });
        let shown = text(&command, &result);
        let lines: Vec<&str> = shown.lines().collect();
        assert_eq!(lines.len(), 2);
        assert_eq!(lines[0].find("UID"), lines[1].find("u1"));
        assert!(
            lines[1].starts_with("billing  waiting (old)  plan"),
            "{shown}"
        );
        assert!(!shown.contains('\u{1b}'));
    }

    #[test]
    fn an_answer_that_changed_stays_json() {
        let command = Command::Gateway(Gateway::List);
        assert_eq!(text(&command, &json!({"new": 1})), r#"{"new":1}"#);
    }
}
