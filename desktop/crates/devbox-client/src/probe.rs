//! What signs in at an address, asked without a credential. `GET /api/info` names the mode, but only to a
//! caller that is signed in, so this reads it from which routes are open.

use std::time::Duration;

use reqwest::Method;
use serde_json::Value;
use url::Url;

use crate::error::Error;
use crate::gateway::{Answer, Auth, Gateway};

const TIMEOUT: Duration = Duration::from_secs(15);
const ACCESS_DOMAIN: &str = ".cloudflareaccess.com";

/// How a gateway wants its clients to sign in.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[non_exhaustive]
pub enum SignIn {
    /// With its access token.
    Token,
    /// Not at all: a proxy in front of it authenticates.
    Proxy,
    /// Through Cloudflare Access.
    Access,
}

/// Asks the gateway at `base_url` how to sign in. [`Error::Redirected`] is a login page that isn't Cloudflare
/// Access's, and [`Error::NotAGateway`] is any other site.
pub async fn probe(base_url: Url, client_version: &str) -> Result<SignIn, Error> {
    let gateway = Gateway::new(base_url, Auth::Proxy, client_version)?;
    let health = match ask(&gateway, &["healthz"]).await? {
        Reply::Access => return Ok(SignIn::Access),
        Reply::Answer(health) => health,
    };
    check_health(&health)?;
    let info = match ask(&gateway, &["api", "info"]).await? {
        Reply::Access => return Ok(SignIn::Access),
        Reply::Answer(info) => info,
    };
    match info.status {
        // A gateway older than this route answers 404, but only to a caller that it lets in.
        200..=299 | 404 => Ok(SignIn::Proxy),
        401 => token_or_access(&gateway).await,
        status => Err(Error::from_answer(status, &info.body)),
    }
}

/// An answer, unless Cloudflare Access gave it in place of the gateway.
enum Reply {
    Access,
    Answer(Answer),
}

async fn ask(gateway: &Gateway, route: &[&str]) -> Result<Reply, Error> {
    let url = gateway.url(route)?;
    let answer = gateway.send(Method::GET, url, None, TIMEOUT).await?;
    match redirect_host(gateway.base(), &answer) {
        Some(host) if host.ends_with(ACCESS_DOMAIN) => Ok(Reply::Access),
        Some(host) => Err(Error::Redirected { host }),
        None => Ok(Reply::Answer(answer)),
    }
}

/// The host that a redirect points to, which is the address's own for a relative one.
fn redirect_host(base: &Url, answer: &Answer) -> Option<String> {
    if !(300..=399).contains(&answer.status) {
        return None;
    }
    let target = base.join(answer.location.as_deref()?).ok()?;
    target.host_str().map(str::to_owned)
}

fn check_health(health: &Answer) -> Result<(), Error> {
    let body = serde_json::from_str::<Value>(&health.body).unwrap_or_default();
    match health.status {
        200..=299 if body["ok"] == true => Ok(()),
        // A proxy whose gateway is down, which is worth another try.
        502..=504 => Err(Error::from_answer(health.status, &health.body)),
        _ => Err(Error::NotAGateway),
    }
}

/// Only the token mode has a form at `/login`: in Access mode the route needs a login too.
async fn token_or_access(gateway: &Gateway) -> Result<SignIn, Error> {
    match ask(gateway, &["login"]).await? {
        Reply::Access => Ok(SignIn::Access),
        Reply::Answer(login) if login.status == 401 => Ok(SignIn::Access),
        Reply::Answer(_) => Ok(SignIn::Token),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testing::serve;

    const HEALTHY: (u16, &str) = (200, r#"{"ok": true}"#);
    const ACCESS: (u16, &str) = (
        302,
        "https://team.cloudflareaccess.com/cdn-cgi/access/login",
    );

    async fn found(answers: &[(u16, &str)]) -> Result<SignIn, Error> {
        let answers = answers.iter().map(|(s, b)| (*s, (*b).to_owned()));
        let server = serve(answers.collect()).await;
        let found = probe(server.gateway.base().clone(), "1.4.0").await;
        for request in server.requests().await {
            assert!(!request.to_lowercase().contains("authorization"));
        }
        found
    }

    #[tokio::test]
    async fn the_open_routes_tell_the_mode() {
        let denied = (401, r#"{"error": "Authentication required"}"#);
        for (answers, mode) in [
            (vec![HEALTHY, (200, "{}")], SignIn::Proxy),
            (vec![HEALTHY, (404, "")], SignIn::Proxy),
            (vec![HEALTHY, denied, (200, "<form>")], SignIn::Token),
            (vec![HEALTHY, denied, (401, "<h1>")], SignIn::Access),
            (vec![ACCESS], SignIn::Access),
            (vec![HEALTHY, ACCESS], SignIn::Access),
        ] {
            assert_eq!(found(&answers).await, Ok(mode), "{answers:?}");
        }
    }

    #[tokio::test]
    async fn another_login_page_is_named() {
        let redirected = |host: &str| {
            Err(Error::Redirected {
                host: host.to_owned(),
            })
        };
        let sso = (302, "https://sso.example.com/start");
        assert_eq!(found(&[sso]).await, redirected("sso.example.com"));
        assert_eq!(found(&[(302, "/login")]).await, redirected("127.0.0.1"));
        let lookalike = (302, "https://cloudflareaccess.com.example.com/");
        let host = "cloudflareaccess.com.example.com";
        assert_eq!(found(&[lookalike]).await, redirected(host));
    }

    #[tokio::test]
    async fn another_site_is_not_a_gateway() {
        for answer in [(200, "<html></html>"), (200, "{}"), (404, "no"), (401, "")] {
            assert_eq!(
                found(&[answer]).await,
                Err(Error::NotAGateway),
                "{answer:?}"
            );
        }
    }

    #[tokio::test]
    async fn a_proxy_without_its_gateway_is_not_another_site() {
        let down = found(&[(502, "<html>Bad gateway</html>")]).await;
        assert!(
            matches!(down, Err(Error::Api { status: 502, .. })),
            "{down:?}"
        );
    }
}
