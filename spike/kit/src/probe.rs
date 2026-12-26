//! Echo time with nothing drawn: the network, the gateway, ttyd and Zellij only.
use link::{Config, Terminal};
use serde_json::Value;
use std::time::Duration;
use tokio::sync::mpsc;
use tokio::time::{sleep, timeout, Instant};

pub fn run(cfg: &Config) -> Result<Value, String> {
    let runtime = tokio::runtime::Runtime::new().map_err(|e| e.to_string())?;
    runtime.block_on(measure(cfg))
}

async fn measure(cfg: &Config) -> Result<Value, String> {
    let (tx, mut rx) = mpsc::unbounded_channel();
    let terminal = Terminal::attach(cfg, cfg.slots[0], 140, 45, move |data| drop(tx.send((Instant::now(), data.to_vec())))).await?;
    quiet(&mut rx).await;
    for line in ["until zellij action toggle-fullscreen; do sleep .1; done\r", "clear; cat >/dev/null\r"] {
        terminal.write(line);
        sleep(Duration::from_millis(1200)).await;
    }
    let mut times = vec![];
    let mut lost = 0;
    for i in 0..200u8 {
        while rx.try_recv().is_ok() {}
        let key = (b'a' + i % 26) as char;
        let sent = Instant::now();
        terminal.write(&key.to_string());
        match timeout(Duration::from_secs(3), echoed(&mut rx, key)).await {
            Ok(Some(at)) => times.push((at - sent).as_secs_f64() * 1e3),
            _ => lost += 1,
        }
        sleep(Duration::from_millis(35 + u64::from(i) * 7 % 11)).await;
    }
    let mut echo = link::percentiles(times);
    echo["lost"] = lost.into();
    terminal.close();
    Ok(serde_json::json!({"echo": echo, "reattach": reattach(cfg).await?}))
}

/// Attaching again to a session: when its first output arrives, and when the last of the first screen does.
async fn reattach(cfg: &Config) -> Result<Value, String> {
    let (mut first, mut last) = (vec![], vec![]);
    for _ in 0..10 {
        sleep(Duration::from_millis(700)).await;
        let (tx, mut rx) = mpsc::unbounded_channel();
        let start = Instant::now();
        let terminal = Terminal::attach(cfg, cfg.slots[0], 140, 45, move |data| drop(tx.send((Instant::now(), data.to_vec())))).await?;
        let Ok(Some((mut at, _))) = timeout(Duration::from_secs(5), rx.recv()).await else { continue };
        first.push((at - start).as_secs_f64() * 1e3);
        while let Ok(Some((next, _))) = timeout(Duration::from_millis(400), rx.recv()).await {
            at = next;
        }
        last.push((at - start).as_secs_f64() * 1e3);
        terminal.close();
    }
    Ok(serde_json::json!({"first_output": link::percentiles(first), "last_output": link::percentiles(last)}))
}

/// Waits until output has arrived and then stopped for a second.
async fn quiet(rx: &mut mpsc::UnboundedReceiver<(Instant, Vec<u8>)>) {
    let _ = timeout(Duration::from_secs(15), rx.recv()).await;
    let end = Instant::now() + Duration::from_secs(30);
    while Instant::now() < end && timeout(Duration::from_secs(1), rx.recv()).await.is_ok() {}
}

/// The arrival time of the first message that draws KEY outside an escape sequence.
async fn echoed(rx: &mut mpsc::UnboundedReceiver<(Instant, Vec<u8>)>, key: char) -> Option<Instant> {
    while let Some((at, data)) = rx.recv().await {
        if plain_text(&data).contains(key) {
            return Some(at);
        }
    }
    None
}

fn plain_text(data: &[u8]) -> String {
    let text = String::from_utf8_lossy(data);
    let mut out = String::new();
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if c != '\x1b' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('[') => while chars.next().is_some_and(|c| !('@'..='~').contains(&c)) {},
            Some(']') => while chars.next().is_some_and(|c| c != '\x07' && c != '\\') {},
            Some('(' | ')') => drop(chars.next()),
            _ => {}
        }
    }
    out
}
