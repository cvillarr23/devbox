//! The address of a gateway, the credential for it, and the headers of every request.

use std::fmt;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use reqwest::header::{
    AUTHORIZATION, CONTENT_TYPE, HeaderMap, HeaderName, HeaderValue, LOCATION, ORIGIN,
};
use reqwest::{Method, redirect};
use rustls::crypto::aws_lc_rs;
use rustls_platform_verifier::BuilderVerifierExt;
use serde_json::Value;
use url::Url;

use crate::error::Error;
use crate::model::Info;

const CLIENT: HeaderName = HeaderName::from_static("x-devbox-client");
pub(crate) const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
/// Shorter than what gateways and proxies keep an idle connection for, so a request doesn't start on one
/// that the other side is just closing.
const IDLE_TIMEOUT: Duration = Duration::from_secs(50);

/// A string that is never printed.
#[derive(Clone)]
pub struct Secret(String);

impl Secret {
    pub fn new(value: impl Into<String>) -> Self {
        Self(value.into())
    }

    /// `text` without the secret, for a body or a message that may repeat it.
    fn remove_from(&self, text: &str) -> String {
        text.replace(&self.0, "[redacted]")
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("[redacted]")
    }
}

/// How this client proves who it is.
#[derive(Clone, Debug)]
#[non_exhaustive]
pub enum Auth {
    /// The gateway's access token.
    Token(Secret),
    /// Nothing: a proxy in front of the gateway authenticates.
    Proxy,
}

/// One gateway. Cheap to clone; the clones share their connections.
#[derive(Clone)]
pub struct Gateway {
    inner: Arc<Inner>,
}

struct Inner {
    base: Url,
    auth: Auth,
    /// What every request sends: who the client is, and the credential.
    common: HeaderMap,
    origin: HeaderValue,
    http: reqwest::Client,
    /// The websockets trust the same certificates as the requests.
    tls: Arc<rustls::ClientConfig>,
    /// The last answer of `GET /api/info`, for the calls that need a feature.
    info: Mutex<Option<Info>>,
}

impl fmt::Debug for Gateway {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Gateway")
            .field("base", &self.inner.base.as_str())
            .field("auth", &self.inner.auth)
            .finish()
    }
}

/// An answer that was read to its end.
pub(crate) struct Answer {
    pub(crate) status: u16,
    pub(crate) body: String,
    /// Where a redirect points, as it was sent.
    pub(crate) location: Option<String>,
}

/// A stream that is open, as its bytes come in.
pub(crate) struct StreamBody {
    gateway: Gateway,
    response: reqwest::Response,
}

impl StreamBody {
    /// The next bytes, or `None` at the end.
    pub(crate) async fn chunk(&mut self) -> Result<Option<Vec<u8>>, Error> {
        let chunk = self.response.chunk().await;
        chunk
            .map(|bytes| bytes.map(Vec::from))
            .map_err(|e| self.gateway.network(e))
    }
}

impl Gateway {
    /// `base_url` is the gateway's origin, such as `https://devbox.example.com`. `client_version` is the
    /// version of the program that uses this crate, such as `1.4.0`. Nothing is sent yet.
    pub fn new(base_url: Url, auth: Auth, client_version: &str) -> Result<Self, Error> {
        check_base(&base_url)?;
        let tls = tls_config()?;
        let inner = Inner {
            common: common_headers(&auth, client_version)?,
            origin: header(&base_url.origin().ascii_serialization(), "the address")?,
            http: http_client(tls.clone())?,
            tls: Arc::new(tls),
            info: Mutex::default(),
            base: base_url,
            auth,
        };
        Ok(Self {
            inner: Arc::new(inner),
        })
    }

    pub(crate) fn base(&self) -> &Url {
        &self.inner.base
    }

    pub(crate) fn tls(&self) -> Arc<rustls::ClientConfig> {
        self.inner.tls.clone()
    }

    pub(crate) fn remember(&self, info: Option<Info>) {
        *self.inner.info.lock().unwrap() = info;
    }

    /// Fails when the gateway doesn't have `feature`. It asks again before it says so, because the gateway
    /// may have been updated.
    pub(crate) async fn require(&self, feature: &str) -> Result<(), Error> {
        let known = |info: &Info| info.has(feature);
        if self.inner.info.lock().unwrap().as_ref().is_some_and(known) {
            return Ok(());
        }
        if known(&self.info().await?) {
            return Ok(());
        }
        let feature = feature.to_owned();
        Err(Error::MissingFeature { feature })
    }

    /// The address of a route. `segments` are percent-encoded.
    pub(crate) fn url(&self, segments: &[&str]) -> Result<Url, Error> {
        if segments.iter().any(|s| matches!(*s, "" | "." | "..")) {
            return Err(Error::invalid("an empty name, or one that is a path"));
        }
        let mut url = self.inner.base.clone();
        url.path_segments_mut()
            .map_err(|()| Error::invalid("the address has no path"))?
            .clear()
            .extend(segments);
        Ok(url)
    }

    /// Opens a stream of server-sent events, which has no time limit of its own.
    pub(crate) async fn open_stream(&self, url: Url) -> Result<StreamBody, Error> {
        let request = self.inner.http.get(url).headers(self.headers(&Method::GET));
        let response = request.send().await.map_err(|e| self.network(e))?;
        let status = response.status();
        if !status.is_success() {
            let body = response.text().await.map_err(|e| self.network(e))?;
            return Err(Error::from_answer(status.as_u16(), &self.redact(&body)));
        }
        if !is_event_stream(response.headers()) {
            return Err(Error::NotAGateway);
        }
        Ok(StreamBody {
            gateway: self.clone(),
            response,
        })
    }

    /// Sends one request and reads its answer, whatever its status. Never tried again: the gateway may have
    /// acted on a request whose answer got lost.
    pub(crate) async fn send(
        &self,
        method: Method,
        url: Url,
        body: Option<&Value>,
        timeout: Duration,
    ) -> Result<Answer, Error> {
        let mut request = self
            .inner
            .http
            .request(method.clone(), url)
            .headers(self.headers(&method))
            .timeout(timeout);
        if let Some(body) = body {
            request = request.body(body.to_string());
        }
        let response = request.send().await.map_err(|e| self.network(e))?;
        let status = response.status().as_u16();
        let location = location(response.headers());
        let body = response.text().await.map_err(|e| self.network(e))?;
        Ok(Answer {
            status,
            body: self.redact(&body),
            location,
        })
    }

    /// The gateway refuses a request that changes something when it has no `Origin` or isn't JSON.
    fn headers(&self, method: &Method) -> HeaderMap {
        let mut headers = self.inner.common.clone();
        if method != Method::GET {
            headers.insert(ORIGIN, self.inner.origin.clone());
            headers.insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
        }
        headers
    }

    /// A websocket starts as a GET, but the gateway checks its `Origin`.
    pub(crate) fn socket_headers(&self) -> HeaderMap {
        let mut headers = self.inner.common.clone();
        headers.insert(ORIGIN, self.inner.origin.clone());
        headers
    }

    pub(crate) fn redact(&self, text: &str) -> String {
        match &self.inner.auth {
            Auth::Token(token) => token.remove_from(text),
            Auth::Proxy => text.to_owned(),
        }
    }

    fn network(&self, error: reqwest::Error) -> Error {
        Error::network(self.redact(&network_reason(&error.without_url())))
    }
}

/// Only an origin: the routes start at `/`, and a user name in the address would be a second credential.
fn check_base(url: &Url) -> Result<(), Error> {
    if !matches!(url.scheme(), "http" | "https") || url.host().is_none() {
        return Err(Error::invalid(
            "the address must start with http:// or https://",
        ));
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(Error::invalid(
            "the address must not hold a user name or password",
        ));
    }
    if url.path() != "/" || url.query().is_some() || url.fragment().is_some() {
        return Err(Error::invalid("the address must not have a path"));
    }
    Ok(())
}

fn common_headers(auth: &Auth, client_version: &str) -> Result<HeaderMap, Error> {
    let mut headers = HeaderMap::new();
    headers.insert(
        CLIENT,
        header(&format!("desktop/{client_version}"), "the client version")?,
    );
    if let Auth::Token(token) = auth {
        headers.insert(AUTHORIZATION, bearer(token)?);
    }
    Ok(headers)
}

/// Marked sensitive, so that no `Debug` output of a request shows it.
fn bearer(token: &Secret) -> Result<HeaderValue, Error> {
    if token.0.is_empty() {
        return Err(Error::invalid("the token is empty"));
    }
    let mut value = header(&format!("Bearer {}", token.0), "the token")?;
    value.set_sensitive(true);
    Ok(value)
}

fn location(headers: &HeaderMap) -> Option<String> {
    let location = headers.get(LOCATION)?.to_str().ok()?;
    Some(location.to_owned())
}

fn is_event_stream(headers: &HeaderMap) -> bool {
    let content_type = headers.get(CONTENT_TYPE).and_then(|v| v.to_str().ok());
    content_type.is_some_and(|v| v.starts_with("text/event-stream"))
}

fn header(value: &str, what: &str) -> Result<HeaderValue, Error> {
    HeaderValue::from_str(value)
        .map_err(|_| Error::invalid(format!("{what} has characters that a request can't send")))
}

/// The system's certificates, so a company's own CA works. The provider is named because rustls panics on
/// its default when a program links two of them.
fn tls_config() -> Result<rustls::ClientConfig, Error> {
    let failed = |e: rustls::Error| Error::network(format!("TLS: {e}"));
    let provider = Arc::new(aws_lc_rs::default_provider());
    let config = rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(failed)?
        .with_platform_verifier()
        .map_err(failed)?
        .with_no_client_auth();
    Ok(config)
}

/// Redirects are not followed, because the token would go with them. Proxies from the environment are not
/// used, because the websockets couldn't use them.
fn http_client(tls: rustls::ClientConfig) -> Result<reqwest::Client, Error> {
    reqwest::Client::builder()
        .tls_backend_preconfigured(tls)
        .redirect(redirect::Policy::none())
        .retry(reqwest::retry::never())
        .no_proxy()
        .connect_timeout(CONNECT_TIMEOUT)
        .pool_idle_timeout(IDLE_TIMEOUT)
        .build()
        .map_err(|e| Error::network(network_reason(&e)))
}

/// The innermost cause, such as `Connection refused`: the outer ones only say that a request failed.
fn network_reason(error: &reqwest::Error) -> String {
    if error.is_timeout() {
        return "timed out".to_owned();
    }
    let mut cause: &dyn std::error::Error = error;
    while let Some(next) = cause.source() {
        cause = next;
    }
    cause.to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testing::{TOKEN, gateway, serve};

    fn base(url: &str) -> Result<Gateway, Error> {
        Gateway::new(Url::parse(url).unwrap(), Auth::Proxy, "1.4.0")
    }

    #[test]
    fn only_an_origin_is_an_address() {
        assert!(base("https://devbox.example.com").is_ok());
        assert!(base("http://127.0.0.1:8080/").is_ok());
        for wrong in [
            "ftp://devbox.example.com",
            "https://me@devbox.example.com",
            "https://devbox.example.com/app",
            "https://devbox.example.com/?a=1",
        ] {
            assert!(matches!(base(wrong), Err(Error::Invalid { .. })), "{wrong}");
        }
    }

    #[test]
    fn a_token_that_no_header_can_hold_is_refused_without_showing_it() {
        for token in ["", "abc-secret\n"] {
            let auth = Auth::Token(Secret::new(token));
            let url = Url::parse("https://devbox.example.com").unwrap();
            let error = Gateway::new(url, auth, "1.4.0").unwrap_err();
            assert!(matches!(error, Error::Invalid { .. }));
            assert!(!format!("{error:?} {error}").contains("abc-secret"));
        }
    }

    #[test]
    fn debug_never_shows_the_token() {
        let gateway = gateway("https://devbox.example.com");
        let shown = format!("{gateway:?} {:?}", gateway.inner.common);
        assert!(!shown.contains(TOKEN), "{shown}");
        assert!(shown.contains("[redacted]"));
    }

    #[test]
    fn names_are_encoded_and_never_a_path() {
        let gateway = gateway("https://devbox.example.com");
        let url = gateway.url(&["api", "sessions", "a/b ?ü"]).unwrap();
        assert_eq!(url.path(), "/api/sessions/a%2Fb%20%3F%C3%BC");
        for name in ["", ".", ".."] {
            assert!(gateway.url(&["api", "sessions", name]).is_err());
        }
    }

    #[tokio::test]
    async fn an_error_body_that_repeats_the_token_loses_it() {
        let body = format!("bad token {TOKEN}");
        let server = serve(vec![(400, body)]).await;
        let url = server.gateway.url(&["api", "info"]).unwrap();
        let answer = server
            .gateway
            .send(Method::GET, url, None, CONNECT_TIMEOUT)
            .await
            .unwrap();
        assert_eq!(answer.body, "bad token [redacted]");
    }

    #[tokio::test]
    async fn no_connection_is_a_network_error_that_says_why() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let address = format!("http://{}", listener.local_addr().unwrap());
        drop(listener);
        let Err(Error::Network { reason }) = gateway(&address).healthz().await else {
            panic!("not a network error");
        };
        assert!(reason.contains("refused"), "{reason}");
    }

    #[tokio::test]
    async fn a_silent_gateway_times_out() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway = gateway(&format!("http://{}", listener.local_addr().unwrap()));
        let url = gateway.url(&["healthz"]).unwrap();
        let answer = gateway
            .send(Method::GET, url, None, Duration::from_millis(100))
            .await;
        let reason = "timed out".to_owned();
        assert_eq!(answer.err(), Some(Error::Network { reason }));
    }
}
