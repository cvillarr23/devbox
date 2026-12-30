//! Starting a session or an agent from the sidebar. The page sends the dialog's fields and, for a child,
//! the parent's uid; the gateway knows the parent by the name that uid has now.

use devbox_client::{Gateway, NewSession, SpawnRequest};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::Gateways;
use super::problem::Problem;

/// The New session dialog's fields. The dashboard puts the parent's name in `parent`; the core ignores it
/// and uses the uid the page sends instead.
#[derive(Debug, Deserialize)]
pub struct StartRequest {
    name: Option<String>,
    environment: Option<String>,
    cwd: Option<String>,
    agent: Option<String>,
    provider: Option<String>,
    model: Option<String>,
    effort: Option<String>,
    prompt: Option<String>,
}

impl StartRequest {
    fn name(&self) -> Result<String, Problem> {
        let name = self.name.as_deref().unwrap_or_default().trim();
        if name.is_empty() {
            return Err(Problem::Invalid {
                reason: "a session needs a name".to_owned(),
            });
        }
        Ok(name.to_owned())
    }

    fn filled(value: &Option<String>) -> Option<String> {
        value
            .as_deref()
            .map(str::trim)
            .filter(|text| !text.is_empty())
            .map(str::to_owned)
    }

    fn new_session(&self) -> Result<NewSession, Problem> {
        Ok(NewSession {
            name: self.name()?,
            environment: Self::filled(&self.environment),
            cwd: Self::filled(&self.cwd),
            ..NewSession::default()
        })
    }

    fn spawn_request(&self, parent: Option<String>) -> Result<SpawnRequest, Problem> {
        Ok(SpawnRequest {
            name: Some(self.name()?),
            environment: Self::filled(&self.environment),
            cwd: Self::filled(&self.cwd),
            agent: Self::filled(&self.agent),
            provider: Self::filled(&self.provider),
            model: Self::filled(&self.model),
            effort: Self::filled(&self.effort),
            prompt: Self::filled(&self.prompt),
            parent,
            ..SpawnRequest::default()
        })
    }
}

/// A session that was created without an agent.
#[derive(Debug, Serialize)]
pub struct Created {
    gateway: String,
    uid: String,
}

/// A session that was started with an agent. `uid` is `None` when the gateway didn't list it yet.
#[derive(Debug, Serialize)]
pub struct Spawned {
    gateway: String,
    uid: Option<String>,
    warning: Option<String>,
}

impl Gateways {
    /// The gateway, or why it can't be asked: removed from the list, or not connected.
    fn gateway(&self, id: &str) -> Result<Gateway, Problem> {
        if self.with_state(id, |_| ()).is_none() {
            return Err(Problem::Removed);
        }
        self.connected(id)
    }

    pub async fn session_create(
        &self,
        id: &str,
        request: StartRequest,
    ) -> Result<Created, Problem> {
        let gateway = self.gateway(id)?;
        let session = gateway.create(&request.new_session()?).await?;
        Ok(Created {
            gateway: id.to_owned(),
            uid: session.uid,
        })
    }

    pub async fn session_spawn(
        &self,
        id: &str,
        parent: Option<&str>,
        request: StartRequest,
    ) -> Result<Spawned, Problem> {
        let (gateway, parent_name) = self.spawn_point(id, parent)?;
        let started = gateway.spawn(&request.spawn_request(parent_name)?).await?;
        // The spawn answer only names the session. A failed read does not undo the start: answer `uid: null`
        // so that the user does not start it twice.
        let uid = gateway
            .session(&started.name)
            .await
            .ok()
            .map(|session| session.uid);
        Ok(Spawned {
            gateway: id.to_owned(),
            uid,
            warning: started.warning,
        })
    }

    /// The connected gateway and, for a child, the parent's present name. An ended parent starts nothing.
    fn spawn_point(
        &self,
        id: &str,
        parent: Option<&str>,
    ) -> Result<(Gateway, Option<String>), Problem> {
        match parent {
            Some(uid) => {
                let (gateway, name) = self.named(id, uid)?;
                Ok((gateway, Some(name)))
            }
            None => Ok((self.gateway(id)?, None)),
        }
    }

    pub async fn gateway_environments(&self, id: &str) -> Result<Value, Problem> {
        Ok(self.gateway(id)?.environments_json().await?)
    }

    pub async fn gateway_providers(&self, id: &str) -> Result<Value, Problem> {
        Ok(self.gateway(id)?.providers_json().await?)
    }

    pub async fn provider_models(
        &self,
        id: &str,
        provider: &str,
        agent: &str,
        environment: &str,
    ) -> Result<Value, Problem> {
        Ok(self
            .gateway(id)?
            .provider_models(provider, agent, environment)
            .await?)
    }

    pub async fn provider_spend(
        &self,
        id: &str,
        provider: &str,
        environment: &str,
    ) -> Result<Value, Problem> {
        Ok(self
            .gateway(id)?
            .provider_spend(provider, environment)
            .await?)
    }
}
