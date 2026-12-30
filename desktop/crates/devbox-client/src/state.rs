//! The sessions of one gateway, kept up to date from its event stream.

use std::collections::HashMap;

use crate::events::Event;
use crate::model::{ActionEvent, Node};

/// A session is known by its uid, because a name can come back as another session. An older gateway may send
/// a node without one: that is known by its name, so that two of them don't replace each other.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
enum Key {
    Uid(String),
    Name(String),
}

impl Key {
    fn of(name: &str, node: &Node) -> Self {
        if node.uid.is_empty() {
            Self::Name(name.to_owned())
        } else {
            Self::Uid(node.uid.clone())
        }
    }
}

/// The sessions of one gateway. Feed it every event of one [`Events`](crate::Events).
#[derive(Clone, Debug, Default)]
pub struct State {
    nodes: HashMap<Key, Node>,
    names: HashMap<String, Key>,
}

impl State {
    pub fn new() -> Self {
        Self::default()
    }

    /// Takes the sessions of a snapshot or a patch, and takes a prompt away that somebody answered. Every other
    /// event changes nothing, so what was known stays while the stream reconnects.
    pub fn apply(&mut self, event: &Event) {
        match event {
            Event::Snapshot { nodes, .. } => {
                *self = Self::default();
                for (name, node) in nodes {
                    self.insert(name, node);
                }
            }
            Event::Patch { nodes, .. } => {
                for (name, node) in nodes {
                    match node {
                        Some(node) => self.insert(name, node),
                        None => self.remove(name),
                    }
                }
            }
            Event::Action(action) => self.drop_answered(action),
            _ => {}
        }
    }

    /// The session with this uid.
    pub fn get(&self, uid: &str) -> Option<&Node> {
        self.nodes.get(&Key::Uid(uid.to_owned()))
    }

    /// The session that has this name now.
    pub fn by_name(&self, name: &str) -> Option<&Node> {
        self.nodes.get(self.names.get(name)?)
    }

    /// Every session, in no order.
    pub fn nodes(&self) -> impl Iterator<Item = &Node> {
        self.nodes.values()
    }

    /// The old session of this name goes first: with another uid it is another session.
    fn insert(&mut self, name: &str, node: &Node) {
        self.remove(name);
        let key = Key::of(name, node);
        self.names.insert(name.to_owned(), key.clone());
        self.nodes.insert(key, node.clone());
    }

    /// The gateway's next patch says the same later. Until then nobody should answer the prompt again.
    fn drop_answered(&mut self, action: &ActionEvent) {
        let Some((name, _pane)) = action.target.rsplit_once(':') else {
            return;
        };
        let key = self.names.get(name);
        if action.result == "delivered"
            && let Some(node) = key.and_then(|key| self.nodes.get_mut(key))
        {
            node.prompts.retain(|prompt| prompt.id != action.prompt_id);
        }
    }

    fn remove(&mut self, name: &str) {
        if let Some(key) = self.names.remove(name) {
            self.nodes.remove(&key);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Prompt;

    fn node(name: &str, uid: &str, title: &str) -> Node {
        Node {
            name: name.to_owned(),
            uid: uid.to_owned(),
            title: title.to_owned(),
            ..Node::default()
        }
    }

    fn snapshot(nodes: &[Node]) -> Event {
        let nodes = nodes.iter().map(|n| (n.name.clone(), n.clone())).collect();
        Event::Snapshot { rev: 1, nodes }
    }

    fn patch(name: &str, node: Option<Node>) -> Event {
        let nodes = [(name.to_owned(), node)].into();
        Event::Patch { rev: 2, nodes }
    }

    fn state(nodes: &[Node]) -> State {
        let mut state = State::new();
        state.apply(&snapshot(nodes));
        state
    }

    #[test]
    fn a_patch_changes_one_session_and_null_removes_it() {
        let mut state = state(&[node("a", "u1", ""), node("b", "u2", "")]);
        state.apply(&patch("a", Some(node("a", "u1", "new"))));
        assert_eq!(state.get("u1").unwrap().title, "new");
        state.apply(&patch("a", None));
        assert_eq!((state.get("u1"), state.by_name("a")), (None, None));
        assert_eq!(state.nodes().count(), 1);
    }

    #[test]
    fn a_name_with_another_uid_is_another_session() {
        let mut state = state(&[node("a", "u1", "")]);
        state.apply(&patch("a", Some(node("a", "u9", ""))));
        assert_eq!(state.get("u1"), None);
        assert_eq!(state.by_name("a").unwrap().uid, "u9");
        assert_eq!(state.nodes().count(), 1);
    }

    fn asking(name: &str, uid: &str, ids: &[&str]) -> Node {
        let prompt = |id: &&str| Prompt {
            id: (*id).to_owned(),
            ..Prompt::default()
        };
        Node {
            prompts: ids.iter().map(prompt).collect(),
            ..node(name, uid, "")
        }
    }

    fn answered(target: &str, result: &str) -> Event {
        Event::Action(ActionEvent {
            target: target.to_owned(),
            prompt_id: "0-1".to_owned(),
            result: result.to_owned(),
            ..ActionEvent::default()
        })
    }

    #[test]
    fn an_answered_prompt_leaves_its_session_only() {
        let mut state = state(&[
            asking("a", "u1", &["0-1", "0-2"]),
            asking("b", "u2", &["0-1"]),
        ]);
        let ids = |state: &State, uid: &str| -> Vec<String> {
            let prompts = &state.get(uid).unwrap().prompts;
            prompts.iter().map(|prompt| prompt.id.clone()).collect()
        };
        for ignored in [answered("a:0", "stale"), answered("gone:0", "delivered")] {
            state.apply(&ignored);
        }
        assert_eq!(ids(&state, "u1"), ["0-1", "0-2"]);
        state.apply(&answered("a:0", "delivered"));
        assert_eq!(ids(&state, "u1"), ["0-2"]);
        assert_eq!(ids(&state, "u2"), ["0-1"]);
    }

    #[test]
    fn a_snapshot_replaces_everything() {
        let mut state = state(&[node("a", "u1", "")]);
        state.apply(&snapshot(&[node("b", "u2", "")]));
        assert_eq!((state.get("u1"), state.by_name("a")), (None, None));
        assert!(state.get("u2").is_some());
    }

    #[test]
    fn sessions_without_a_uid_are_kept_apart() {
        let mut state = state(&[node("a", "", "one"), node("b", "", "two")]);
        assert_eq!(state.nodes().count(), 2);
        assert_eq!(state.by_name("a").unwrap().title, "one");
        assert_eq!(state.get(""), None);
        state.apply(&patch("a", Some(node("a", "u1", "one"))));
        assert_eq!(state.nodes().count(), 2);
        assert!(state.get("u1").is_some());
    }
}
