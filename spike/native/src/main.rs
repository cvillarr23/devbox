//! The native yardstick: a bare gpui window that draws alacritty_terminal grids and runs the same measurements
//! as the page, except reattach and resize.
mod pane;

use alacritty_terminal::index::Point as Cell;
use futures::channel::{mpsc, oneshot};
use futures::StreamExt;
use gpui::{canvas, div, point, prelude::*, px, rgb, size, App, AsyncWindowContext, Bounds, Context, Pixels, TextAlign, WeakEntity, Window, WindowBounds, WindowOptions};
use link::{Config, Terminal};
use pane::{Pane, Size, FONT};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::cell::Cell as Shared;
use std::rc::Rc;
use std::time::{Duration, Instant};

const FONT_SIZE: f32 = 13.0;
const LINE_HEIGHT: f32 = 17.0;
const LARGE: Size = Size { cols: 140, rows: 45 };
const SMALL: Size = Size { cols: 80, rows: 24 };

/// Fires with the time of the first paint that shows KEY at the cell.
struct Watch {
    pane: usize,
    at: Cell,
    key: char,
    painted: oneshot::Sender<Instant>,
}

struct Kit {
    config: Config,
    runtime: tokio::runtime::Runtime,
    panes: Vec<Pane>,
    watch: Option<Watch>,
    incoming: mpsc::UnboundedSender<(usize, Vec<u8>)>,
    last_data: Instant,
    full: Vec<u16>,
    next_id: usize,
}

type Kits = WeakEntity<Kit>;
type Result<T> = std::result::Result<T, String>;

impl Kit {
    fn new(config: Config, window: &mut Window, cx: &mut Context<Self>) -> Self {
        let (incoming, data) = mpsc::unbounded();
        cx.spawn(async move |kit, cx| Self::receive(kit, data, cx).await).detach();
        cx.spawn_in(window, async move |kit, cx| {
            run_steps(&kit, cx).await;
            link::emit(&json!({"done": true}));
            std::process::exit(0);
        })
        .detach();
        let runtime = tokio::runtime::Runtime::new().expect("runtime");
        Self { config, runtime, panes: vec![], watch: None, incoming, last_data: Instant::now(), full: vec![], next_id: 0 }
    }

    /// Feeds everything that has arrived to the grids, then asks for one redraw.
    async fn receive(kit: Kits, mut data: mpsc::UnboundedReceiver<(usize, Vec<u8>)>, cx: &mut gpui::AsyncApp) {
        while let Some(first) = data.next().await {
            let mut batch = vec![first];
            while let Ok(more) = data.try_recv() {
                batch.push(more);
            }
            let fed = kit.update(cx, |kit, cx| {
                kit.last_data = Instant::now();
                for (id, bytes) in &batch {
                    if let Some(pane) = kit.panes.iter_mut().find(|p| p.id == *id) {
                        pane.feed(bytes);
                    }
                }
                cx.notify();
            });
            if fed.is_err() {
                return;
            }
        }
    }

    fn pane(&self, id: usize) -> &Pane {
        self.panes.iter().find(|p| p.id == id).expect("open pane")
    }

    /// The watch, once its key is on the grid about to be painted.
    fn due_watch(&mut self) -> Option<oneshot::Sender<Instant>> {
        let watch = self.watch.as_ref()?;
        if !self.pane(watch.pane).shows(watch.at, watch.key) {
            return None;
        }
        self.watch.take().map(|w| w.painted)
    }
}

impl Render for Kit {
    fn render(&mut self, _: &mut Window, _: &mut Context<Self>) -> impl IntoElement {
        let due = self.due_watch();
        let columns = if self.panes.len() > 1 { 4 } else { 1 };
        let views: Vec<_> = self.panes.iter().map(draw_pane).collect();
        let last = canvas(|_, _, _| (), move |_, _, _, _| drop(due.map(|d| d.send(Instant::now()))));
        div().size_full().bg(rgb(0x111315)).flex().flex_col().child(div().size_full().grid().grid_cols(columns).gap_1().children(views)).child(last)
    }
}

fn draw_pane(pane: &Pane) -> impl IntoElement {
    let rows = pane.rows();
    let paint = move |bounds: Bounds<Pixels>, _: (), window: &mut Window, cx: &mut App| {
        let system = window.text_system().clone();
        let cell = system.ch_advance(system.resolve_font(&gpui::font(FONT)), px(FONT_SIZE)).ok();
        for (i, row) in rows.into_iter().enumerate() {
            let origin = point(bounds.origin.x, bounds.origin.y + px(LINE_HEIGHT * i as f32));
            let line = system.shape_line(row.text.into(), px(FONT_SIZE), &row.runs, cell);
            let _ = line.paint_background(origin, px(LINE_HEIGHT), TextAlign::Left, None, window, cx);
            let _ = line.paint(origin, px(LINE_HEIGHT), TextAlign::Left, None, window, cx);
        }
    };
    div().overflow_hidden().size_full().child(canvas(|_, _, _| (), paint).size_full())
}

async fn run_steps(kit: &Kits, cx: &mut AsyncWindowContext) {
    for name in ["idle", "echo", "raw", "flood"] {
        let result = match name {
            "idle" => idle(kit, cx).await,
            "echo" => echo(kit, cx).await,
            "raw" => raw(kit, cx).await,
            _ => flood(kit, cx).await,
        };
        link::emit(&json!({"result": {name: result.unwrap_or_else(|error| json!({"error": error}))}}));
    }
}

async fn sleep(ms: u64, cx: &mut AsyncWindowContext) {
    cx.background_executor().timer(Duration::from_millis(ms)).await;
}

fn with<R>(kit: &Kits, cx: &mut AsyncWindowContext, f: impl FnOnce(&mut Kit, &mut Context<Kit>) -> R) -> Result<R> {
    kit.update(cx, f).map_err(|e| e.to_string())
}

async fn open(kit: &Kits, slot: Option<u16>, size: Size, cx: &mut AsyncWindowContext) -> Result<usize> {
    let (id, session, connecting) = with(kit, cx, |kit, cx| {
        kit.next_id += 1;
        let pane = Pane::new(kit.next_id, size);
        let session = pane.session.clone();
        kit.panes.push(pane);
        cx.notify();
        (kit.next_id, session, slot.map(|slot| connect(kit, slot, size)))
    })?;
    if let Some(connecting) = connecting {
        let terminal = connecting.await.map_err(|e| e.to_string())??;
        let _ = session.0.set(terminal);
    }
    Ok(id)
}

fn connect(kit: &Kit, slot: u16, size: Size) -> tokio::task::JoinHandle<Result<Terminal>> {
    let (config, incoming, id) = (kit.config.clone(), kit.incoming.clone(), kit.next_id);
    kit.runtime.spawn(async move {
        let send = move |data: &[u8]| drop(incoming.unbounded_send((id, data.to_vec())));
        Terminal::attach(&config, slot, size.cols as u16, size.rows as u16, send).await
    })
}

fn close(kit: &Kits, id: usize, cx: &mut AsyncWindowContext) -> Result<()> {
    with(kit, cx, |kit, cx| {
        kit.pane(id).session.0.get().inspect(|t| t.close());
        kit.panes.retain(|p| p.id != id);
        cx.notify();
    })
}

fn type_text(kit: &Kits, id: usize, text: &str, cx: &mut AsyncWindowContext) -> Result<()> {
    with(kit, cx, |kit, _| kit.pane(id).type_text(text))
}

async fn run(kit: &Kits, id: usize, line: &str, cx: &mut AsyncWindowContext) -> Result<()> {
    type_text(kit, id, &format!("{line}\r"), cx)?;
    sleep(1200, cx).await;
    Ok(())
}

/// The attach has drawn and gone quiet for a second.
async fn settled(kit: &Kits, cx: &mut AsyncWindowContext) -> Result<()> {
    let start = Instant::now();
    sleep(1500, cx).await;
    while start.elapsed() < Duration::from_secs(30) && with(kit, cx, |kit, _| kit.last_data.elapsed() < Duration::from_secs(1))? {
        sleep(100, cx).await;
    }
    Ok(())
}

/// The session's shell pane fills the terminal, once per session: the action is a toggle.
async fn fullscreen(kit: &Kits, id: usize, slot: u16, cx: &mut AsyncWindowContext) -> Result<()> {
    settled(kit, cx).await?;
    if with(kit, cx, |kit, _| kit.full.contains(&slot))? {
        return Ok(());
    }
    // Zellij can drop what is typed while a session is still starting, so this types until the shell answers.
    // A new word each time: an earlier step's answer doesn't show that the shell is free now.
    static ASKED: AtomicUsize = AtomicUsize::new(0);
    let word = format!("READY{}", ASKED.fetch_add(1, Ordering::Relaxed));
    let answer = format!("KIT-{word}");
    for _ in 0..15 {
        if !shows_line(kit, id, &answer, cx) {
            type_text(kit, id, &format!("\x15printf 'KIT-%s\\n' {word}\r"), cx)?;
            sleep(2000, cx).await;
        }
    }
    if !shows_line(kit, id, &answer, cx) {
        return Err("the shell did not start".into());
    }
    if shows_line(kit, id, "FULLSCREEN", cx) {
        return with(kit, cx, |kit, _| kit.full.push(slot));
    }
    // Sent once and then waited for: on a slow server a second toggle would undo the first.
    run(kit, id, "until zellij action toggle-fullscreen; do sleep .1; done", cx).await?;
    let limit = Instant::now() + Duration::from_secs(60);
    while !shows_line(kit, id, "FULLSCREEN", cx) {
        if Instant::now() > limit {
            return Err("the pane did not fill the window".into());
        }
        sleep(50, cx).await;
    }
    with(kit, cx, |kit, _| kit.full.push(slot))
}

/// Types COUNT keys from START; each one's time runs from the send to the end of the paint that shows it in its cell.
/// The cell is counted, not read from the cursor, which is elsewhere while Zellij redraws another pane.
async fn keys(kit: &Kits, id: usize, start: Cell, count: usize, gap: u64, stop_at: Option<&str>, cx: &mut AsyncWindowContext) -> Result<Value> {
    let (mut times, mut lost, mut missed) = (vec![], 0, 0);
    let mut at = start;
    for i in 0..count {
        if missed == 5 || stop_at.is_some_and(|text| shows_line(kit, id, text, cx)) {
            break;
        }
        if i % 40 == 39 {
            type_text(kit, id, "\r", cx)?;
            at = Cell::new(at.line + 1, start.column);
            sleep(200, cx).await;
        }
        let key = (b'a' + (i % 26) as u8) as char;
        let (painted, seen) = oneshot::channel();
        let sent = with(kit, cx, |kit, _| {
            kit.watch = Some(Watch { pane: id, at, key, painted });
            let sent = Instant::now();
            kit.pane(id).type_text(&key.to_string());
            sent
        })?;
        at.column += 1;
        let limit = cx.background_executor().timer(Duration::from_secs(3));
        match futures::future::select(seen, limit).await {
            futures::future::Either::Left((Ok(at), _)) => {
                times.push((at - sent).as_secs_f64() * 1e3);
                missed = 0;
            }
            _ => {
                lost += 1;
                missed += 1;
            }
        }
        with(kit, cx, |kit, _| kit.watch = None)?;
        sleep(gap + (i as u64 * 7) % 11, cx).await;
    }
    let mut result = link::percentiles(times);
    result["lost"] = lost.into();
    Ok(result)
}

/// A line of output holds TEXT. The echoed command line, which names `sleep`, doesn't count.
fn shows_line(kit: &Kits, id: usize, text: &str, cx: &mut AsyncWindowContext) -> bool {
    with(kit, cx, |kit, _| kit.pane(id).screen().iter().any(|l| l.contains(text) && !l.contains("sleep"))).unwrap_or(true)
}

async fn echo(kit: &Kits, cx: &mut AsyncWindowContext) -> Result<Value> {
    let slot = with(kit, cx, |kit, _| kit.config.slots[0])?;
    let id = open(kit, Some(slot), LARGE, cx).await?;
    fullscreen(kit, id, slot, cx).await?;
    run(kit, id, "clear; cat >/dev/null", cx).await?;
    let start = with(kit, cx, |kit, _| kit.pane(id).cursor())?;
    let result = keys(kit, id, start, 200, 35, None, cx).await?;
    type_text(kit, id, "\x03", cx)?;
    sleep(300, cx).await;
    close(kit, id, cx)?;
    Ok(result)
}

async fn flood(kit: &Kits, cx: &mut AsyncWindowContext) -> Result<Value> {
    let slot = with(kit, cx, |kit, _| kit.config.slots[1])?;
    let id = open(kit, Some(slot), LARGE, cx).await?;
    settled(kit, cx).await?;
    let text = "the quick brown fox jumps over the lazy dog 0123456789 the quick brown fox";
    let print = format!("sleep 12; for i in 1 2 3 4; do yes \"{text}\" | head -c 50000000; done; echo; echo KIT-END; sleep 600");
    type_text(kit, id, &format!("until zellij action new-pane -d down -- sh -c '{print}'; do sleep .1; done; until zellij action move-focus up; do sleep .1; done; printf 'KIT-%s\\n' SPLIT\r"), cx)?;
    let limit = Instant::now() + Duration::from_secs(30);
    while !shows_line(kit, id, "KIT-SPLIT", cx) {
        if Instant::now() > limit {
            return Err("Zellij did not split the screen".into());
        }
        sleep(50, cx).await;
    }
    run(kit, id, "clear; cat >/dev/null", cx).await?;
    let first = with(kit, cx, |kit, _| kit.pane(id).cursor())?;
    if first.line.0 > LARGE.rows as i32 / 2 {
        return Err("the upper pane did not get the focus".into());
    }
    let limit = Instant::now() + Duration::from_secs(30);
    while Instant::now() < limit && !shows_line(kit, id, "quick brown", cx) {
        sleep(16, cx).await;
    }
    let frames = Frames::watch(cx)?;
    let start = Instant::now();
    let mut result = keys(kit, id, first, 400, 30, Some("KIT-END"), cx).await?;
    result["worst_frame_ms"] = frames.stop().into();
    result["seconds"] = start.elapsed().as_secs_f64().into();
    result["ended"] = shows_line(kit, id, "KIT-END", cx).into();
    close(kit, id, cx)?;
    Ok(result)
}

/// Bytes straight to the grid, one chunk per turn of the event loop, drawn as frames come.
async fn raw(kit: &Kits, cx: &mut AsyncWindowContext) -> Result<Value> {
    let id = open(kit, None, LARGE, cx).await?;
    let mb = with(kit, cx, |kit, _| kit.config.raw_mb)?;
    let chunk = link::raw_chunk();
    let count = (mb as usize * 1_000_000).div_ceil(chunk.len());
    let frames = Frames::watch(cx)?;
    let start = Instant::now();
    for _ in 0..count {
        with(kit, cx, |kit, cx| {
            kit.panes.iter_mut().filter(|p| p.id == id).for_each(|p| p.feed(&chunk));
            cx.notify();
        })?;
        cx.background_executor().timer(Duration::from_micros(1)).await;
    }
    let seconds = start.elapsed().as_secs_f64();
    let megabytes = (count * chunk.len()) as f64 / 1e6;
    let result = json!({"mb": megabytes.round(), "seconds": (seconds * 10.0).round() / 10.0, "mb_per_s": (megabytes / seconds * 10.0).round() / 10.0, "worst_frame_ms": frames.stop()});
    close(kit, id, cx)?;
    Ok(result)
}

/// Eight quiet panes on screen while the runner samples CPU and memory.
async fn idle(kit: &Kits, cx: &mut AsyncWindowContext) -> Result<Value> {
    let (slots, seconds) = with(kit, cx, |kit, _| (kit.config.slots.clone(), kit.config.idle_seconds))?;
    let mut ids = vec![];
    for slot in &slots {
        ids.push(open(kit, Some(*slot), SMALL, cx).await?);
    }
    let outcome = sit_idle(kit, &ids, &slots, seconds, cx).await;
    // Also after a failure: the next steps use the same sessions.
    for id in &ids {
        type_text(kit, *id, "\x03", cx)?;
    }
    sleep(500, cx).await;
    for id in &ids {
        close(kit, *id, cx)?;
    }
    outcome.map(|()| json!({"panes": ids.len()}))
}

async fn sit_idle(kit: &Kits, ids: &[usize], slots: &[u16], seconds: u32, cx: &mut AsyncWindowContext) -> Result<()> {
    settled(kit, cx).await?;
    for (id, slot) in ids.iter().zip(slots) {
        fullscreen(kit, *id, *slot, cx).await?;
        type_text(kit, *id, "clear; cat >/dev/null\r", cx)?;
    }
    sleep(3000, cx).await;
    link::emit(&json!({"mark": "idle", "seconds": seconds}));
    sleep(u64::from(seconds) * 1000 + 500, cx).await;
    Ok(())
}

/// The longest gap between frames while it runs.
struct Frames {
    worst: Rc<Shared<Duration>>,
    last: Rc<Shared<Instant>>,
    on: Rc<Shared<bool>>,
}

impl Frames {
    fn watch(cx: &mut AsyncWindowContext) -> Result<Self> {
        let frames = Self { worst: Rc::default(), last: Rc::new(Shared::new(Instant::now())), on: Rc::new(Shared::new(true)) };
        let (worst, last, on) = (frames.worst.clone(), frames.last.clone(), frames.on.clone());
        cx.update(|window, _| tick(window, worst, last, on)).map_err(|e| e.to_string())?;
        Ok(frames)
    }

    fn stop(self) -> u64 {
        self.on.set(false);
        self.worst.get().max(self.last.get().elapsed()).as_millis() as u64
    }
}

fn tick(window: &Window, worst: Rc<Shared<Duration>>, last: Rc<Shared<Instant>>, on: Rc<Shared<bool>>) {
    window.on_next_frame(move |window, _| {
        worst.set(worst.get().max(last.get().elapsed()));
        last.set(Instant::now());
        if on.get() {
            tick(window, worst, last, on);
        }
    });
}

fn main() {
    let config = Config::from_stdin();
    link::emit(&json!({"result": {"versions": {"gpui": "0.3.0", "alacritty_terminal": "0.26.0"}}}));
    gpui_platform::application().run(move |cx: &mut App| {
        let bounds = Bounds::centered(None, size(px(1280.), px(860.)), cx);
        let options = WindowOptions { window_bounds: Some(WindowBounds::Windowed(bounds)), ..Default::default() };
        cx.open_window(options, |window, cx| cx.new(|cx| Kit::new(config, window, cx))).detach();
        cx.activate(true);
    });
}
