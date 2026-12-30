//! The gateways and sessions as scripts read them. No address, token or text of a prompt goes in here.

use devbox_client::Node;
use devbox_client::model::{Prompt, PullRequest};
use devbox_desktop_cli::protocol;
use serde_json::json;

use super::{GatewaySessions, Gateways, Status, View};
use crate::control::Catalog;

impl Catalog for Gateways {
    fn gateways(&self) -> Vec<protocol::Gateway> {
        self.overview().gateways.into_iter().map(gateway).collect()
    }

    fn sessions(&self) -> Vec<protocol::Session> {
        let all = Gateways::sessions(self);
        all.iter().flat_map(sessions_of).collect()
    }
}

fn gateway(view: View) -> protocol::Gateway {
    protocol::Gateway {
        id: view.id,
        label: view.label,
        status: kind(&view.status),
        version: view.version,
    }
}

/// The status's name on the page, without its reason.
fn kind(status: &Status) -> String {
    json!(status)["kind"]
        .as_str()
        .unwrap_or_default()
        .to_owned()
}

fn sessions_of(own: &GatewaySessions) -> Vec<protocol::Session> {
    let nodes = own.nodes.iter();
    nodes.map(|node| session(own, node)).collect()
}

fn session(own: &GatewaySessions, node: &Node) -> protocol::Session {
    let attention = node.attention.as_ref();
    protocol::Session {
        gateway: own.gateway.clone(),
        uid: node.uid.clone(),
        name: node.name.clone(),
        title: node.title.clone(),
        state: node.state.as_str().to_owned(),
        level: attention.map(|attention| attention.level.as_str().to_owned()),
        reason: attention.map(|attention| attention.reason.clone()),
        branch: node.branch.clone(),
        prs: node.prs.iter().map(pull_request).collect(),
        prompts: node.prompts.iter().map(prompt).collect(),
        stale: own.stale,
    }
}

fn pull_request(pr: &PullRequest) -> protocol::PullRequest {
    protocol::PullRequest {
        reference: pr.reference.clone(),
        url: pr.url.clone(),
        title: pr.title.clone(),
        state: pr.state.clone(),
        draft: pr.draft,
    }
}

fn prompt(prompt: &Prompt) -> protocol::Prompt {
    protocol::Prompt {
        id: prompt.id.clone(),
        kind: prompt.prompt_type.as_str().to_owned(),
        agent: prompt.agent.clone(),
        created_at: prompt.created_at,
    }
}
