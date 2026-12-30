//! What the gateway sends. A field that is missing, null or of another type gets its default, and one this
//! crate doesn't know is kept in `extra`, so a newer or older gateway never makes a whole answer fail.

use std::collections::BTreeMap;

use serde::de::{DeserializeOwned, Deserializer};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

/// The value, or its default when the gateway sent something else than expected.
fn lenient<'de, D, T>(deserializer: D) -> Result<T, D::Error>
where
    D: Deserializer<'de>,
    T: DeserializeOwned + Default,
{
    let value = Value::deserialize(deserializer)?;
    Ok(serde_json::from_value(value).unwrap_or_default())
}

/// A struct whose fields are all [`lenient`], plus `extra`.
macro_rules! model {
    ($(#[$meta:meta])* $name:ident {
        $($(#[$field_meta:meta])* $field:ident: $type:ty,)*
    }) => {
        $(#[$meta])*
        #[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
        #[serde(default)]
        pub struct $name {
            $(
                $(#[$field_meta])*
                #[serde(deserialize_with = "lenient")]
                pub $field: $type,
            )*
            /// The fields this crate doesn't know.
            #[serde(flatten)]
            pub extra: Map<String, Value>,
        }
    };
}

/// An enum of strings with `Other` for the ones this crate doesn't know. A missing value is `Other("")`.
macro_rules! open_enum {
    ($(#[$meta:meta])* $name:ident { $($variant:ident = $text:literal,)* }) => {
        $(#[$meta])*
        #[derive(Clone, Debug, PartialEq, Eq, Hash, Deserialize, Serialize)]
        #[serde(from = "String", into = "String")]
        pub enum $name {
            $($variant,)*
            Other(String),
        }

        impl $name {
            pub fn as_str(&self) -> &str {
                match self {
                    $(Self::$variant => $text,)*
                    Self::Other(text) => text,
                }
            }
        }

        impl From<String> for $name {
            fn from(text: String) -> Self {
                match text.as_str() {
                    $($text => Self::$variant,)*
                    _ => Self::Other(text),
                }
            }
        }

        impl From<$name> for String {
            fn from(value: $name) -> Self {
                value.as_str().to_owned()
            }
        }

        impl Default for $name {
            fn default() -> Self {
                Self::Other(String::new())
            }
        }
    };
}

open_enum! {
    /// Whether the gateway holds the session's terminal.
    Connection {
        Starting = "starting",
        Connected = "connected",
        Disconnected = "disconnected",
        Failed = "failed",
        Stopped = "stopped",
    }
}

open_enum! {
    /// What a session or one of its agents is doing.
    SessionState {
        Waiting = "waiting",
        Working = "working",
        Done = "done",
        Unavailable = "unavailable",
        Idle = "idle",
    }
}

open_enum! {
    /// How much a session needs the user, the most urgent first.
    Level {
        Needs = "needs",
        Check = "check",
        OnTrack = "ontrack",
        Idle = "idle",
    }
}

open_enum! {
    Workflow {
        Ticket = "ticket",
        Spike = "spike",
        Pm = "pm",
        None = "none",
    }
}

open_enum! {
    /// `You` waits on the user. `Now` is the first step that is neither done nor theirs.
    StepState {
        Done = "done",
        You = "you",
        Now = "now",
        Todo = "todo",
    }
}

open_enum! {
    PromptType {
        Question = "question",
        Plan = "plan",
        Permission = "permission",
        Trust = "trust",
        Input = "input",
    }
}

open_enum! {
    MessageKind {
        Update = "update",
        Question = "question",
        Blocker = "blocker",
        Contract = "contract",
        Review = "review",
        Done = "done",
        Github = "github",
    }
}

model! {
    /// The gateway: its version and what it can do.
    Info {
        version: String,
        features: Vec<String>,
        auth_mode: String,
        /// `all`, or `access-only`: then a caller with a token may not act as the user.
        user_actions: String,
        token_port: bool,
        public_url: String,
        server_time: f64,
    }
}

impl Info {
    /// Whether the gateway has `feature`, such as `terminal-uid`.
    pub fn has(&self, feature: &str) -> bool {
        self.features.iter().any(|f| f == feature)
    }
}

model! {
    /// An entry of the session list.
    Session {
        name: String,
        /// Tells this session from a later one with the same name, and addresses its terminal.
        uid: String,
        environment: String,
        env_type: String,
        connection: Connection,
        restore_status: Option<String>,
        status: SessionState,
        title: String,
        description: String,
        color: String,
        cwd: String,
        /// Empty, or `shell`.
        kind: String,
        /// Empty, `session` or `session:pane`.
        parent: String,
        parent_gone: bool,
        parent_uid: String,
        auto_nudge: bool,
        auto_approve_plans: bool,
        started_at: Option<f64>,
        last_activity_at: Option<f64>,
        agent_names: Vec<String>,
        unread: u64,
        needs_open: u64,
        todo: Option<Todo>,
        blockers: u64,
        pr_list: Vec<PullRequest>,
        usage: Option<Usage>,
        /// `None` when it is unknown or the session has no agent.
        model: Option<AgentModel>,
        work_item: Option<WorkItem>,
        work_item_shown: Option<WorkItem>,
        attention: Option<Attention>,
        rollup: Option<Rollup>,
        view_url: Option<String>,
        cwd_missing: bool,
    }
}

model! {
    /// A session in the event stream.
    Node {
        name: String,
        /// Tells this session from a later one with the same name, and addresses its terminal.
        uid: String,
        title: String,
        parent: String,
        parent_gone: bool,
        /// Empty, or `shell`.
        kind: String,
        auto_nudge: bool,
        auto_approve_plans: bool,
        children: Vec<String>,
        environment: String,
        connection: Connection,
        state: SessionState,
        agents: Vec<Agent>,
        prompts: Vec<Prompt>,
        unread: u64,
        last_activity_at: Option<f64>,
        branch: String,
        /// `None` when unknown, for example on a macOS target.
        ports: Option<Vec<Port>>,
        usage: Option<Usage>,
        /// `None` when it is unknown or the session has no agent.
        model: Option<AgentModel>,
        /// Whether somebody types into it now, and the holders of the lease.
        typing: bool,
        typing_by: Vec<String>,
        /// The links that wait to be claimed.
        link_ids: Vec<String>,
        pr: Option<PullRequest>,
        prs: Vec<PullRequest>,
        work_item: Option<WorkItem>,
        ended_at: Option<f64>,
        holding: bool,
        needs_open: u64,
        todo: Option<Todo>,
        blockers: u64,
        attention: Option<Attention>,
        /// `None` for a session without children.
        rollup: Option<Rollup>,
    }
}

model! {
    /// The model that a session's agent runs on.
    AgentModel {
        /// Such as `claude-opus-5-5`.
        id: String,
        /// What serves it: a provider's label, `Claude plan` or `Codex plan`.
        via: String,
    }
}

model! {
    /// An agent in one pane of a session.
    Agent {
        pane: String,
        agent: String,
        state: SessionState,
        since: Option<f64>,
        version: String,
    }
}

model! {
    /// A session's status, as [`ack`](crate::Gateway::ack) answers it.
    Status {
        state: SessionState,
        connection: Connection,
        unread: u64,
        agents: Vec<Agent>,
    }
}

model! {
    Attention {
        level: Level,
        /// The cause, such as `pr_ready` or `plan`.
        reason: String,
        /// The PR or prompt behind the reason.
        #[serde(rename = "ref")]
        reference: Option<String>,
        since: Option<f64>,
        /// Send it as `base_rev` with an [`AttentionAction`](crate::AttentionAction).
        rev: u64,
        seen_at: Option<f64>,
        snoozed_until: Option<f64>,
        snooze_next_event: bool,
        workflow: Workflow,
        steps: Vec<Step>,
        prs_total: Option<u64>,
    }
}

model! {
    /// One step of a workflow, with counts when it counts something.
    Step {
        id: String,
        state: StepState,
        n: Option<u64>,
        of: Option<u64>,
    }
}

model! {
    /// How many of a PM's descendants need something.
    Rollup {
        needs: u64,
        check: u64,
        unreaped: u64,
    }
}

model! {
    /// What an agent waits for. The part that matches `type` is set.
    Prompt {
        id: String,
        agent: String,
        #[serde(rename = "type")]
        prompt_type: PromptType,
        created_at: Option<f64>,
        /// `pending`, or `answering` while an answer is typed.
        status: String,
        lease_until: Option<f64>,
        /// What the agent said before it asked.
        context: String,
        question: Option<QuestionSet>,
        plan: Option<Plan>,
        trust: Option<Trust>,
        permission: Option<Permission>,
        choices: Vec<Choice>,
    }
}

model! {
    QuestionSet {
        questions: Vec<Question>,
    }
}

model! {
    Question {
        question: String,
        header: String,
        #[serde(rename = "multiSelect")]
        multi_select: bool,
        options: Vec<QuestionOption>,
    }
}

model! {
    QuestionOption {
        label: String,
        description: String,
    }
}

model! {
    Plan {
        text: String,
        path: String,
    }
}

model! {
    /// The folder to trust.
    Trust {
        path: String,
    }
}

model! {
    Permission {
        tool: String,
        summary: String,
        /// A shortened preview of what the tool gets.
        input: Value,
    }
}

model! {
    /// An answer that a prompt offers. `text` says that it takes a note.
    Choice {
        id: String,
        label: String,
        text: bool,
    }
}

model! {
    PullRequest {
        #[serde(rename = "ref")]
        reference: String,
        url: String,
        title: String,
        state: String,
        draft: bool,
        review: Option<String>,
        checks: Option<String>,
        lifecycle: String,
        updated_at: Option<f64>,
    }
}

model! {
    /// An issue or ticket.
    WorkItem {
        provider: String,
        key: String,
        title: String,
        state: String,
        url: String,
        parent: Option<Box<WorkItem>>,
    }
}

model! {
    Todo {
        done: u64,
        total: u64,
    }
}

model! {
    /// How full an agent's context is, and what it cost.
    Usage {
        context: Option<u64>,
        window: Option<u64>,
        pct: Option<f64>,
        ttl: Option<f64>,
        cost: Option<f64>,
    }
}

model! {
    /// A TCP port that the session's processes listen on.
    Port {
        port: u16,
        address: String,
        pid: Option<u32>,
        command: String,
    }
}

model! {
    /// Where sessions can run.
    Environment {
        name: String,
        #[serde(rename = "type")]
        env_type: String,
        default: bool,
        /// The settings of its type, such as the host.
        config: Map<String, Value>,
        source: String,
        shadows: bool,
    }
}

model! {
    /// A session that [`spawn`](crate::Gateway::spawn) started.
    Spawned {
        name: String,
        url: String,
        parent: String,
        cwd: String,
        environment: String,
        provider: Option<String>,
        model: Option<String>,
        warning: Option<String>,
    }
}

model! {
    /// One message between a session and the user or another session.
    Message {
        id: Option<u64>,
        at: Option<f64>,
        kind: MessageKind,
        body: String,
        from: Party,
        to: Party,
        /// `in` or `out`, as seen from the session that was asked.
        direction: String,
        read_at: Option<f64>,
    }
}

model! {
    /// One end of a message. The user is the session `user`.
    Party {
        session: String,
        pane: Option<String>,
    }
}

model! {
    /// Where a sent message went. `id` is `None` while it waits for an offline target.
    Delivery {
        to: String,
        id: Option<u64>,
        delivery: Value,
    }
}

model! {
    /// Who may type into a terminal, and until when (epoch seconds).
    Lease {
        holder: String,
        until: f64,
    }
}

model! {
    /// Somebody answered a prompt.
    ActionEvent {
        /// `session:pane`.
        target: String,
        prompt_id: String,
        result: String,
        via: Option<String>,
    }
}

open_enum! {
    /// Where a link is that wasn't opened yet: nobody has it, a viewer is opening it, or a viewer couldn't.
    LinkStatus {
        Pending = "pending",
        Claimed = "claimed",
        Blocked = "blocked",
    }
}

model! {
    /// A link that an agent asked the viewer to open.
    Link {
        id: String,
        /// The session's name.
        session: String,
        url: String,
        status: LinkStatus,
        /// Whether the viewer that asked can claim it now.
        can_claim: bool,
    }
}

model! {
    /// An agent asked the viewer to open a link.
    LinkEvent {
        session: String,
        id: String,
        created_at: Option<f64>,
    }
}

model! {
    /// A session has needed the user for a few seconds.
    AttentionEvent {
        session: String,
        level: Level,
        reason: String,
        at: Option<f64>,
        #[serde(rename = "ref")]
        reference: Option<String>,
        /// Set, like the next two, when the reason is a prompt.
        prompt_id: Option<String>,
        prompt_type: Option<PromptType>,
        /// The parent's name, empty without one.
        pm: Option<String>,
    }
}

open_enum! {
    /// What the other viewers do with a session's terminal.
    Viewing {
        Shown = "shown",
        Recent = "recent",
        Free = "free",
    }
}

model! {
    /// The gateway's own browser.
    Browser {
        running: bool,
        /// Whether the gateway has what it takes to run one.
        available: bool,
    }
}

model! {
    /// What the gateway tells a window about its terminals, by session name.
    ViewerStates {
        terminals: BTreeMap<String, Viewing>,
        /// The terminals of this window that the gateway closed since the last message.
        closed: Vec<String>,
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_node_reads_what_the_gateway_sends() {
        let node: Node = serde_json::from_value(json!({
            "name": "billing-api", "uid": "9a2e", "connection": "connected", "state": "waiting",
            "agents": [{"pane": "0", "agent": "claude", "state": "waiting", "since": 1764460000}],
            "prompts": [{"id": "0-17", "type": "plan", "plan": {"text": "1. Add a queue"},
                         "choices": [{"id": "no_note", "label": "No", "text": true}]}],
            "attention": {"level": "needs", "reason": "pr_ready", "ref": "acme/billing#41", "rev": 3,
                          "steps": [{"id": "pr", "state": "you", "n": 1, "of": 2}]},
            "model": {"id": "claude-opus-5-5", "via": "Claude plan"},
            "rollup": null, "ports": null, "last_activity_at": 1764460100.5
        }))
        .unwrap();
        assert_eq!(node.connection, Connection::Connected);
        assert_eq!(node.agents[0].since, Some(1_764_460_000.0));
        assert_eq!(node.prompts[0].prompt_type, PromptType::Plan);
        assert!(node.prompts[0].choices[0].text);
        assert_eq!(node.model.unwrap().via, "Claude plan");
        let attention = node.attention.unwrap();
        assert_eq!(attention.reference.as_deref(), Some("acme/billing#41"));
        assert_eq!(attention.steps[0].state, StepState::You);
        assert_eq!((node.rollup, node.ports), (None, None));
    }

    #[test]
    fn unknown_fields_and_values_are_kept() {
        let sent = json!({"name": "a", "state": "dreaming", "mood": {"good": true}});
        let node: Node = serde_json::from_value(sent).unwrap();
        assert_eq!(node.state, SessionState::Other("dreaming".to_owned()));
        assert_eq!(node.extra["mood"], json!({"good": true}));
        let back = serde_json::to_value(&node).unwrap();
        assert_eq!(back["state"], "dreaming");
        assert_eq!(back["mood"], json!({"good": true}));
    }

    #[test]
    fn missing_null_and_wrong_fields_get_their_default() {
        let sent = json!({"name": "a", "unread": "many", "title": null, "agents": {"0": 1}, "connection": 7});
        let node: Node = serde_json::from_value(sent).unwrap();
        let expected = Node {
            name: "a".to_owned(),
            ..Node::default()
        };
        assert_eq!(node, expected);
    }

    #[test]
    fn info_knows_its_features() {
        let info: Info = serde_json::from_value(json!({"features": ["terminal-uid"]})).unwrap();
        assert!(info.has("terminal-uid"));
        assert!(!info.has("terminal"));
    }
}
