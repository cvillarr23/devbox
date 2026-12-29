//! Opening a websocket to the gateway, with the same credential, certificates and refusals as the requests.

use std::time::Duration;

use futures_util::{Sink, SinkExt, Stream, StreamExt};
use reqwest::header::{LOCATION, SEC_WEBSOCKET_PROTOCOL};
use tokio::io::{AsyncRead, AsyncWrite};
use tokio::net::TcpStream;
use tokio::time::timeout;
use tokio_rustls::TlsConnector;
use tokio_rustls::rustls::pki_types::ServerName;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::tungstenite::handshake::client::{Request, Response};
use tokio_tungstenite::tungstenite::protocol::WebSocketConfig;
use tokio_tungstenite::tungstenite::{Error as WsError, Message};
use tokio_tungstenite::{WebSocketStream, client_async_with_config};
use url::{Host, Url};

use crate::error::Error;
use crate::gateway::{CONNECT_TIMEOUT, Gateway};

const OPEN_TIMEOUT: Duration = Duration::from_secs(30);
pub(crate) const CLOSE_TIMEOUT: Duration = Duration::from_secs(2);
/// The gateway pings every 20 seconds. Two missing pings are a dead connection.
const SILENCE: Duration = Duration::from_secs(50);
/// The gateway's own limit, for both directions.
pub(crate) const MAX_MESSAGE: usize = 16 * 1024 * 1024;

pub(crate) type Socket = WebSocketStream<Box<dyn Connection>>;

/// TCP, or TLS over it.
pub(crate) trait Connection: AsyncRead + AsyncWrite + Send + Unpin {}
impl<T: AsyncRead + AsyncWrite + Send + Unpin> Connection for T {}

impl Gateway {
    /// Opens the websocket at `url`, an address of [`Gateway::url`].
    pub(crate) async fn open_socket(
        &self,
        url: Url,
        protocol: Option<&'static str>,
    ) -> Result<Socket, Error> {
        let open = async {
            let request = self.socket_request(&url, protocol)?;
            let stream = self.connect(&url).await?;
            let opened = client_async_with_config(request, stream, Some(config())).await;
            opened
                .map(|(socket, _)| socket)
                .map_err(|e| self.refusal(e))
        };
        timeout(OPEN_TIMEOUT, open).await.map_err(timed_out)?
    }

    fn socket_request(&self, url: &Url, protocol: Option<&'static str>) -> Result<Request, Error> {
        let scheme = if url.scheme() == "https" { "wss" } else { "ws" };
        let address = format!("{scheme}{}", &url.as_str()[url.scheme().len()..]);
        let mut request = address
            .into_client_request()
            .map_err(|_| Error::invalid("the address can't be a websocket's"))?;
        request.headers_mut().extend(self.socket_headers());
        if let Some(protocol) = protocol {
            let value = protocol.parse().expect("a plain word is a header value");
            request.headers_mut().insert(SEC_WEBSOCKET_PROTOCOL, value);
        }
        Ok(request)
    }

    async fn connect(&self, url: &Url) -> Result<Box<dyn Connection>, Error> {
        let (host, port) = host_and_port(url)?;
        let connected = timeout(CONNECT_TIMEOUT, TcpStream::connect((host.as_str(), port))).await;
        let stream = connected.map_err(timed_out)?.map_err(io_error)?;
        // Nagle's algorithm would hold single keys back.
        stream.set_nodelay(true).map_err(io_error)?;
        if url.scheme() != "https" {
            return Ok(Box::new(stream));
        }
        let name = ServerName::try_from(host)
            .map_err(|_| Error::invalid("the address has a host name that TLS can't check"))?;
        let tls = TlsConnector::from(self.tls());
        let stream = tls.connect(name, stream).await.map_err(io_error)?;
        Ok(Box::new(stream))
    }

    /// Why the gateway did not open a websocket.
    fn refusal(&self, error: WsError) -> Error {
        match error {
            WsError::Http(response) if self.asks_to_log_in(&response) => Error::Unauthorized,
            WsError::Http(response) if response.status().as_u16() < 400 => Error::NotAGateway,
            WsError::Http(response) => {
                let body = response.body().as_deref().unwrap_or_default();
                let body = self.redact(&String::from_utf8_lossy(body));
                Error::from_answer(response.status().as_u16(), &body)
            }
            WsError::Protocol(_) | WsError::HttpFormat(_) => Error::NotAGateway,
            error => self.broken(error),
        }
    }

    /// A terminal's address is a page too, so with a wrong token the gateway sends the caller to its login
    /// page instead of answering 401.
    fn asks_to_log_in(&self, response: &Response) -> bool {
        let location = response.headers().get(LOCATION);
        let target = location
            .and_then(|v| v.to_str().ok())
            .and_then(|v| self.base().join(v).ok());
        response.status().is_redirection()
            && target.is_some_and(|t| t.origin() == self.base().origin() && t.path() == "/login")
    }

    /// The error of a websocket that was open.
    pub(crate) fn broken(&self, error: WsError) -> Error {
        match error {
            WsError::Io(error) => io_error(error),
            error => Error::network(self.redact(&error.to_string())),
        }
    }

    /// The next message, pings included. Reading is also what answers the pings.
    pub(crate) async fn next_message(
        &self,
        socket: &mut (impl Stream<Item = Result<Message, WsError>> + Unpin),
    ) -> Result<Message, Error> {
        match timeout(SILENCE, socket.next()).await {
            Ok(Some(Ok(message))) => Ok(message),
            Ok(Some(Err(error))) => Err(self.broken(error)),
            Ok(None) => Err(Error::network("the gateway closed the connection")),
            Err(_) => Err(Error::network("the gateway went silent")),
        }
    }
}

/// Says goodbye, so that the gateway lets go at once. A gateway that doesn't listen can't hold it up.
pub(crate) async fn close(socket: &mut (impl Sink<Message, Error = WsError> + Unpin)) {
    let _ = timeout(CLOSE_TIMEOUT, socket.close()).await;
}

fn config() -> WebSocketConfig {
    WebSocketConfig::default()
        .max_message_size(Some(MAX_MESSAGE))
        .max_frame_size(Some(MAX_MESSAGE))
}

/// The host without the brackets that an IPv6 address has in a URL.
fn host_and_port(url: &Url) -> Result<(String, u16), Error> {
    let host = match url.host() {
        Some(Host::Domain(name)) => name.to_owned(),
        Some(Host::Ipv4(address)) => address.to_string(),
        Some(Host::Ipv6(address)) => address.to_string(),
        None => return Err(Error::invalid("the address has no host")),
    };
    let port = url.port_or_known_default();
    Ok((
        host,
        port.ok_or_else(|| Error::invalid("the address has no port"))?,
    ))
}

fn timed_out(_: tokio::time::error::Elapsed) -> Error {
    Error::network("timed out")
}

fn io_error(error: std::io::Error) -> Error {
    Error::network(error.to_string())
}

#[cfg(test)]
mod tests {
    use futures_util::stream;

    use super::*;
    use crate::testing::{gateway, serve};

    async fn refused(status: u16, body: &str) -> (Error, Vec<String>) {
        let server = serve(vec![(status, body.to_owned())]).await;
        let url = server.gateway.url(&["s", "u-1", "ws"]).unwrap();
        let error = server.gateway.open_socket(url, Some("tty")).await.err();
        (error.unwrap(), server.requests().await)
    }

    #[tokio::test]
    async fn only_a_redirect_to_the_gateways_own_login_is_unauthorized() {
        assert_eq!(refused(302, "/login").await.0, Error::Unauthorized);
        for elsewhere in ["https://login.example.com/login", "/other"] {
            let (error, requests) = refused(302, elsewhere).await;
            assert_eq!(error, Error::NotAGateway, "{elsewhere}");
            assert_eq!(requests.len(), 1);
        }
    }

    #[tokio::test]
    async fn a_refused_websocket_follows_the_error_table() {
        assert_eq!(refused(401, "{}").await.0, Error::Unauthorized);
        assert_eq!(refused(200, "<html></html>").await.0, Error::NotAGateway);
        let unavailable = refused(503, "Session is disconnected.").await.0;
        assert!(
            matches!(unavailable, Error::Unavailable { .. }),
            "{unavailable:?}"
        );
    }

    #[tokio::test(start_paused = true)]
    async fn fifty_silent_seconds_end_a_socket() {
        let start = tokio::time::Instant::now();
        let gateway = gateway("https://devbox.example.com");
        let read = gateway.next_message(&mut stream::pending()).await;
        assert_eq!(read, Err(Error::network("the gateway went silent")));
        assert_eq!(start.elapsed().as_secs(), 50);
    }

    #[test]
    fn an_ipv6_address_loses_its_brackets() {
        let parts = |url: &str| host_and_port(&Url::parse(url).unwrap()).unwrap();
        assert_eq!(parts("http://[::1]:8080"), ("::1".to_owned(), 8080));
        let name = "devbox.example.com".to_owned();
        assert_eq!(parts("https://devbox.example.com"), (name, 443));
    }
}
