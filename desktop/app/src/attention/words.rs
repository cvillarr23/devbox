//! What a notification says: the session's title, the reason in the dashboard's words and the gateway.
//! Never a prompt's text, a message or a path.

use devbox_client::Node;

use super::tracker::{Key, Note};

/// The words of `reasonView` in `app/web/ui/session/attention-model.js`, which
/// `tests/web/desktop/attention.test.mjs` compares with this table.
const REASONS: &[(&str, &str)] = &[
    ("prompt", "prompt waiting"),
    ("question", "question"),
    ("plan", "plan to approve"),
    ("stuck", "stuck"),
    ("ci_red", "failed"),
    ("pr_ready", "ready"),
    ("blocked", "blocked"),
    ("needs_item", "needs you"),
    ("step", "comments to read"),
    ("stalled", "stalled"),
    ("unreaped", "done · unreaped"),
    ("done", "done"),
    ("changes_requested", "changes requested"),
    ("ci_wait", "waiting on CI"),
    ("waiting_on", "Waiting on"),
    ("working", "working"),
    ("idle", "idle"),
];

/// The note for one session.
pub fn one(key: &Key, gateway: &str, node: &Node) -> Note {
    let title = match node.title.is_empty() {
        true => &node.name,
        false => &node.title,
    };
    Note {
        opens: Some(key.clone()),
        title: title.clone(),
        body: format!("{} · {gateway}", reason(node)),
    }
}

/// One note for COUNT sessions, naming each gateway once.
pub fn several<'a>(count: usize, gateways: impl Iterator<Item = &'a str>) -> Note {
    let mut named: Vec<&str> = Vec::new();
    for label in gateways {
        if !named.contains(&label) {
            named.push(label);
        }
    }
    Note {
        opens: None,
        title: format!("{count} sessions need you"),
        body: named.join(", "),
    }
}

/// As the dashboard's name line reads, with the PR's number where the cause is a PR. A node without an
/// attention block is at needs because its agent waits, which is a prompt.
pub(crate) fn reason(node: &Node) -> String {
    let attention = node.attention.as_ref();
    let name = attention.map_or("prompt", |a| a.reason.as_str());
    let found = REASONS.iter().find(|(reason, _)| *reason == name);
    let words = found.map_or("needs you", |(_, words)| words);
    let reference = attention.and_then(|a| a.reference.as_deref());
    let number = reference.and_then(pr_number);
    match (name, number, reference) {
        // These words lead: "Waiting on #231", "Waiting on kid-2".
        ("waiting_on", Some(number), _) => format!("{words} #{number}"),
        ("waiting_on", None, Some(session)) => format!("{words} {session}"),
        (_, Some(number), _) => format!("#{number} {words}"),
        _ => words.to_owned(),
    }
}

/// The number of a `owner/repo#231` ref. A prompt's id has none.
fn pr_number(reference: &str) -> Option<u64> {
    let (repo, number) = reference.rsplit_once('#')?;
    number.parse().ok().filter(|_| !repo.is_empty())
}

#[cfg(test)]
mod tests {
    use devbox_client::model::Attention;

    use super::*;

    fn node(reason: &str, reference: Option<&str>) -> Node {
        Node {
            name: "api".to_owned(),
            attention: Some(Attention {
                reason: reason.to_owned(),
                reference: reference.map(str::to_owned),
                ..Attention::default()
            }),
            ..Node::default()
        }
    }

    #[test]
    fn the_body_is_the_reason_and_the_gateway() {
        let key = Key {
            gateway: "g".to_owned(),
            uid: "u".to_owned(),
        };
        let mut ready = node("pr_ready", Some("acme/web#231"));
        assert_eq!(one(&key, "Work", &ready).title, "api");
        assert_eq!(one(&key, "Work", &ready).body, "#231 ready · Work");
        ready.title = "Fix login".to_owned();
        assert_eq!(one(&key, "Work", &ready).title, "Fix login");
    }

    #[test]
    fn a_prompt_id_is_not_shown() {
        assert_eq!(reason(&node("plan", Some("0-3"))), "plan to approve");
        assert_eq!(
            reason(&node("waiting_on", Some("kid-2"))),
            "Waiting on kid-2"
        );
        assert_eq!(reason(&node("new_reason", None)), "needs you");
        assert_eq!(reason(&Node::default()), "prompt waiting");
    }
}
