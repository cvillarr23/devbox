//! A small HTTP server for the unit tests: it gives fixed answers and keeps the requests.

use futures_util::{SinkExt, StreamExt};
use reqwest::header::{HeaderMap, HeaderValue, SEC_WEBSOCKET_PROTOCOL};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::task::JoinHandle;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::tungstenite::handshake::server::{ErrorResponse, Request, Response};
use tokio_tungstenite::tungstenite::protocol::CloseFrame;
use tokio_tungstenite::{WebSocketStream, accept_hdr_async};
use url::Url;

use crate::{Auth, Gateway, Info, Secret};

pub(crate) const TOKEN: &str = "token-that-stays-secret";

pub(crate) struct Server {
    pub(crate) gateway: Gateway,
    requests: JoinHandle<Vec<String>>,
}

impl Server {
    /// The requests, head and body, once every answer was given.
    pub(crate) async fn requests(self) -> Vec<String> {
        self.requests.await.unwrap()
    }
}

pub(crate) fn gateway(address: &str) -> Gateway {
    let auth = Auth::Token(Secret::new(TOKEN));
    Gateway::new(Url::parse(address).unwrap(), auth, "1.4.0").unwrap()
}

/// Answers one request with each of `answers`, a status and a body. A 3xx redirects to its body.
pub(crate) async fn serve(answers: Vec<(u16, String)>) -> Server {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let gateway = gateway(&format!("http://{}", listener.local_addr().unwrap()));
    let requests = tokio::spawn(async move {
        let mut requests = Vec::new();
        for (status, body) in answers {
            let (mut stream, _) = listener.accept().await.unwrap();
            requests.push(read_request(&mut stream).await);
            stream
                .write_all(answer(status, &body).as_bytes())
                .await
                .unwrap();
        }
        requests
    });
    Server { gateway, requests }
}

fn answer(status: u16, body: &str) -> String {
    let (location, body) = match status {
        300..=399 => (format!("Location: {body}\r\n"), ""),
        _ => (String::new(), body),
    };
    let length = body.len();
    format!(
        "HTTP/1.1 {status} X\r\n{location}Content-Length: {length}\r\nConnection: close\r\n\r\n{body}"
    )
}

async fn read_request(stream: &mut TcpStream) -> String {
    let mut bytes = Vec::new();
    loop {
        let text = String::from_utf8_lossy(&bytes).into_owned();
        if is_complete(&text) {
            return text;
        }
        assert_ne!(stream.read_buf(&mut bytes).await.unwrap(), 0, "{text}");
    }
}

fn is_complete(request: &str) -> bool {
    let Some((head, body)) = request.split_once("\r\n\r\n") else {
        return false;
    };
    let length = head
        .to_lowercase()
        .lines()
        .find_map(|line| line.strip_prefix("content-length: ")?.parse().ok())
        .unwrap_or(0);
    body.len() >= length
}

/// A server for websockets, with a gateway that already knows its one feature.
pub(crate) struct SocketServer {
    pub(crate) gateway: Gateway,
    listener: TcpListener,
}

impl SocketServer {
    pub(crate) async fn start(feature: &str) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway = gateway(&format!("http://{}", listener.local_addr().unwrap()));
        gateway.remember(Some(Info {
            features: vec![feature.to_owned()],
            ..Info::default()
        }));
        Self { gateway, listener }
    }

    pub(crate) fn origin(&self) -> String {
        format!("http://{}", self.listener.local_addr().unwrap())
    }

    pub(crate) async fn accept(&self) -> Accepted {
        let (stream, _) = self.listener.accept().await.unwrap();
        let (mut path, mut headers) = (String::new(), HeaderMap::new());
        #[allow(clippy::result_large_err)] // the library's own type
        let answer = |request: &Request, mut response: Response| -> Result<_, ErrorResponse> {
            path = request.uri().to_string();
            headers = request.headers().clone();
            if headers.contains_key(SEC_WEBSOCKET_PROTOCOL) {
                let tty = HeaderValue::from_static("tty");
                response.headers_mut().insert(SEC_WEBSOCKET_PROTOCOL, tty);
            }
            Ok(response)
        };
        let socket = accept_hdr_async(stream, answer).await.unwrap();
        Accepted {
            path,
            headers,
            socket,
        }
    }
}

/// The server's side of one websocket.
pub(crate) struct Accepted {
    pub(crate) path: String,
    headers: HeaderMap,
    socket: WebSocketStream<TcpStream>,
}

impl Accepted {
    pub(crate) fn header(&self, name: &str) -> &str {
        self.headers[name].to_str().unwrap()
    }

    pub(crate) async fn next(&mut self) -> Message {
        self.socket.next().await.unwrap().unwrap()
    }

    /// The content of the next message.
    pub(crate) async fn read(&mut self) -> Vec<u8> {
        self.next().await.into_data().to_vec()
    }

    pub(crate) async fn send(&mut self, message: Message) {
        self.socket.send(message).await.unwrap();
    }

    pub(crate) async fn close(&mut self, code: u16) {
        let reason = "".into();
        let code = code.into();
        let frame = CloseFrame { code, reason };
        self.socket.close(Some(frame)).await.unwrap();
    }

    /// Waits until the other side is gone.
    pub(crate) async fn ended(&mut self) {
        while let Some(Ok(_)) = self.socket.next().await {}
    }
}
