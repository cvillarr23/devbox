//! A small HTTP server for the unit tests: it gives fixed answers and keeps the requests.

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::task::JoinHandle;
use url::Url;

use crate::{Auth, Gateway, Secret};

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
