//! What every Rust host shares: the ttyd connection, the runner's config line and the raw feed.
use futures_util::{SinkExt, StreamExt};
use serde::{Deserialize, Serialize};
use std::io::{BufRead, Write};
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::{client::IntoClientRequest, http::HeaderValue, Message};

/// The one line of JSON the runner writes to a host's stdin.
#[derive(Clone, Serialize, Deserialize)]
pub struct Config {
    pub url: String,
    pub token: String,
    pub slots: Vec<u16>,
    pub renderer: String,
    pub mode: String,
    pub steps: Option<Vec<String>>,
    pub raw_mb: u32,
    pub idle_seconds: u32,
}

/// The config without its secret, for a webview.
#[derive(Clone, Serialize)]
pub struct PageConfig {
    pub slots: Vec<u16>,
    pub renderer: String,
    pub steps: Option<Vec<String>>,
    pub raw_mb: u32,
    pub idle_seconds: u32,
}

impl Config {
    pub fn from_stdin() -> Self {
        let mut line = String::new();
        std::io::stdin().lock().read_line(&mut line).expect("config line on stdin");
        serde_json::from_str(&line).expect("config is JSON")
    }

    pub fn page(&self) -> PageConfig {
        PageConfig {
            slots: self.slots.clone(),
            renderer: self.renderer.clone(),
            steps: self.steps.clone(),
            raw_mb: self.raw_mb,
            idle_seconds: self.idle_seconds,
        }
    }
}

/// One JSON object per line on stdout, for the runner.
pub fn emit(message: &serde_json::Value) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{message}");
    let _ = out.flush();
}

/// An open terminal connection. Dropping it, or `close`, ends the connection.
pub struct Terminal {
    tx: mpsc::UnboundedSender<Message>,
}

impl Terminal {
    /// Attaches to a session. `on_data` gets terminal output as it arrives, without ttyd's leading type byte.
    pub async fn attach(cfg: &Config, slot: u16, cols: u16, rows: u16, on_data: impl Fn(&[u8]) + Send + 'static) -> Result<Self, String> {
        let request = attach_request(cfg, slot)?;
        // Nagle's algorithm would hold single keystrokes back.
        let (socket, _) = tokio_tungstenite::connect_async_with_config(request, None, true).await.map_err(|_| "terminal connection failed".to_string())?;
        let (mut sink, mut stream) = socket.split();
        let hello = serde_json::json!({"AuthToken": "", "columns": cols, "rows": rows}).to_string();
        sink.send(Message::text(hello)).await.map_err(|_| "terminal connection closed".to_string())?;
        let (tx, mut rx) = mpsc::unbounded_channel::<Message>();
        tokio::spawn(async move {
            while let Some(message) = rx.recv().await {
                let closing = matches!(message, Message::Close(_));
                if sink.send(message).await.is_err() || closing {
                    break;
                }
            }
        });
        let pong = tx.downgrade();
        tokio::spawn(async move {
            while let Some(Ok(message)) = stream.next().await {
                match message {
                    Message::Binary(data) if data.first() == Some(&b'0') => on_data(&data[1..]),
                    Message::Ping(data) => {
                        if let Some(tx) = pong.upgrade() {
                            let _ = tx.send(Message::Pong(data));
                        }
                    }
                    _ => {}
                }
            }
        });
        Ok(Self { tx })
    }

    pub fn write(&self, text: &str) {
        self.send(b'0', text.as_bytes());
    }

    pub fn resize(&self, cols: u16, rows: u16) {
        self.send(b'1', serde_json::json!({"columns": cols, "rows": rows}).to_string().as_bytes());
    }

    /// Asks ttyd to pause or resume the session's output.
    pub fn flow(&self, on: bool) {
        self.send(if on { b'3' } else { b'2' }, &[]);
    }

    pub fn close(&self) {
        let _ = self.tx.send(Message::Close(None));
    }

    fn send(&self, kind: u8, body: &[u8]) {
        let mut frame = Vec::with_capacity(body.len() + 1);
        frame.push(kind);
        frame.extend_from_slice(body);
        let _ = self.tx.send(Message::binary(frame));
    }
}

impl Drop for Terminal {
    fn drop(&mut self) {
        self.close();
    }
}

fn attach_request(cfg: &Config, slot: u16) -> Result<tokio_tungstenite::tungstenite::handshake::client::Request, String> {
    let url = format!("{}/s/{slot}/ws", cfg.url.replacen("http", "ws", 1));
    let mut request = url.into_client_request().map_err(|_| "bad gateway address".to_string())?;
    let header = |v: &str| HeaderValue::from_str(v).map_err(|_| "bad token or address".to_string());
    request.headers_mut().insert("Authorization", header(&format!("Bearer {}", cfg.token))?);
    request.headers_mut().insert("Origin", header(&cfg.url)?);
    request.headers_mut().insert("Sec-WebSocket-Protocol", HeaderValue::from_static("tty"));
    Ok(request)
}

/// 64 KiB of coloured, log-like lines: the same generator as the Electron host.
pub fn raw_chunk() -> Vec<u8> {
    let mut out = String::new();
    let mut i = 0;
    while out.len() < 65536 {
        out += &format!("\x1b[3{}m{i:08}\x1b[0m the quick brown fox jumps over the lazy dog \x1b[1mbold\x1b[0m 0123456789\r\n", i % 8);
        i += 1;
    }
    out.truncate(65536);
    out.into_bytes()
}

/// n, p50, p95 and max in milliseconds, rounded to 0.1.
pub fn percentiles(mut values: Vec<f64>) -> serde_json::Value {
    values.sort_by(f64::total_cmp);
    let round = |v: f64| (v * 10.0).round() / 10.0;
    let at = |p: f64| values.get(((values.len() as f64 * p) as usize).min(values.len().saturating_sub(1))).copied().map(round);
    serde_json::json!({"n": values.len(), "p50": at(0.5), "p95": at(0.95), "max": values.last().copied().map(round)})
}
