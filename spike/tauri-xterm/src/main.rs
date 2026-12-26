//! Tauri host: Rust owns the connections and the token, and the webview only draws.
use link::{Config, PageConfig, Terminal};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::State;
use tokio::sync::Semaphore;

/// Raw chunks the page may have in hand at once.
const WINDOW: usize = 16;

struct Host {
    config: Config,
    terminals: Mutex<HashMap<u32, Terminal>>,
    raw: Mutex<RawFeed>,
}

struct RawFeed {
    left: u64,
    credit: Arc<Semaphore>,
}

#[tauri::command]
fn config(host: State<'_, Host>) -> PageConfig {
    host.config.page()
}

#[tauri::command]
async fn open(host: State<'_, Host>, id: u32, slot: u16, cols: u16, rows: u16, on_data: Channel<InvokeResponseBody>) -> Result<(), String> {
    let send = move |data: &[u8]| drop(on_data.send(InvokeResponseBody::Raw(data.to_vec())));
    let terminal = Terminal::attach(&host.config, slot, cols, rows, send).await?;
    host.terminals.lock().unwrap().insert(id, terminal);
    Ok(())
}

#[tauri::command]
fn write(host: State<'_, Host>, id: u32, text: String) {
    if let Some(terminal) = host.terminals.lock().unwrap().get(&id) {
        terminal.write(&text);
    }
}

#[tauri::command]
fn resize(host: State<'_, Host>, id: u32, cols: u16, rows: u16) {
    if let Some(terminal) = host.terminals.lock().unwrap().get(&id) {
        terminal.resize(cols, rows);
    }
}

#[tauri::command]
fn flow(host: State<'_, Host>, id: u32, on: bool) {
    if let Some(terminal) = host.terminals.lock().unwrap().get(&id) {
        terminal.flow(on);
    }
}

#[tauri::command]
fn close(host: State<'_, Host>, id: u32) {
    host.terminals.lock().unwrap().remove(&id);
}

/// Feeds the page without a gateway, keeping at most WINDOW chunks in flight.
#[tauri::command]
async fn raw(host: State<'_, Host>, mb: u32, on_data: Channel<InvokeResponseBody>) -> Result<(), String> {
    let chunk = link::raw_chunk();
    let count = (u64::from(mb) * 1_000_000).div_ceil(chunk.len() as u64);
    let credit = Arc::new(Semaphore::new(WINDOW));
    *host.raw.lock().unwrap() = RawFeed { left: count, credit: credit.clone() };
    for _ in 0..count {
        credit.acquire().await.map_err(|e| e.to_string())?.forget();
        on_data.send(InvokeResponseBody::Raw(chunk.clone())).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// The page has drawn a chunk. True once it was the last one.
#[tauri::command]
fn raw_ack(host: State<'_, Host>) -> bool {
    let mut feed = host.raw.lock().unwrap();
    feed.left = feed.left.saturating_sub(1);
    feed.credit.add_permits(1);
    feed.left == 0
}

#[tauri::command]
fn emit(app: tauri::AppHandle, message: serde_json::Value) {
    link::emit(&message);
    if message["done"] == true {
        app.exit(0);
    }
}

fn main() {
    let host = Host {
        config: Config::from_stdin(),
        terminals: Mutex::default(),
        raw: Mutex::new(RawFeed { left: 0, credit: Arc::new(Semaphore::new(0)) }),
    };
    link::emit(&serde_json::json!({"result": {"versions": {"tauri": tauri::VERSION, "webview": tauri::webview_version().ok()}}}));
    tauri::Builder::default()
        .manage(host)
        .invoke_handler(tauri::generate_handler![config, open, write, resize, flow, close, raw, raw_ack, emit])
        .run(tauri::generate_context!())
        .expect("window");
}
