//! One terminal: alacritty's grid, fed by a session, and the text rows gpui draws from it.
use alacritty_terminal::event::{Event, EventListener};
use alacritty_terminal::grid::Dimensions;
use alacritty_terminal::index::{Column, Line, Point};
use alacritty_terminal::term::cell::Flags;
use alacritty_terminal::term::{Config, Term};
use alacritty_terminal::vte::ansi::{Color, NamedColor, Processor, StdSyncHandler};
use gpui::{font, rgb, FontWeight, Hsla, TextRun};
use std::sync::{Arc, OnceLock};

pub const FONT: &str = if cfg!(target_os = "macos") { "Menlo" } else { "DejaVu Sans Mono" };
const FOREGROUND: u32 = 0xd8dee9;
const PALETTE: [u32; 16] = [
    0x2e3436, 0xcc0000, 0x4e9a06, 0xc4a000, 0x3465a4, 0x75507b, 0x06989a, 0xd3d7cf, 0x555753, 0xef2929, 0x8ae234, 0xfce94f, 0x729fcf, 0xad7fa8,
    0x34e2e2, 0xeeeeec,
];

/// Sends the terminal's own answers (device queries) back to the session.
#[derive(Clone, Default)]
pub struct Replies(pub Arc<OnceLock<link::Terminal>>);

impl EventListener for Replies {
    fn send_event(&self, event: Event) {
        if let (Event::PtyWrite(text), Some(terminal)) = (event, self.0.get()) {
            terminal.write(&text);
        }
    }
}

#[derive(Clone, Copy)]
pub struct Size {
    pub cols: usize,
    pub rows: usize,
}

impl Dimensions for Size {
    fn total_lines(&self) -> usize {
        self.rows
    }
    fn screen_lines(&self) -> usize {
        self.rows
    }
    fn columns(&self) -> usize {
        self.cols
    }
}

pub struct Pane {
    pub id: usize,
    pub term: Term<Replies>,
    pub session: Replies,
    parser: Processor<StdSyncHandler>,
}

pub struct Row {
    pub text: String,
    pub runs: Vec<TextRun>,
}

impl Pane {
    pub fn new(id: usize, size: Size) -> Self {
        let session = Replies::default();
        let config = Config { scrolling_history: 1000, ..Default::default() };
        Self { id, term: Term::new(config, &size, session.clone()), session, parser: Processor::new() }
    }

    pub fn feed(&mut self, data: &[u8]) {
        self.parser.advance(&mut self.term, data);
    }

    pub fn type_text(&self, text: &str) {
        if let Some(terminal) = self.session.0.get() {
            terminal.write(text);
        }
    }

    pub fn cursor(&self) -> Point {
        self.term.grid().cursor.point
    }

    pub fn shows(&self, at: Point, key: char) -> bool {
        self.term.grid()[at].c == key
    }

    pub fn screen(&self) -> Vec<String> {
        self.rows().into_iter().map(|row| row.text).collect()
    }

    pub fn rows(&self) -> Vec<Row> {
        (0..self.term.screen_lines()).map(|line| self.row(Line(line as i32))).collect()
    }

    /// The line's text, with one style run per stretch of equal colours.
    fn row(&self, line: Line) -> Row {
        let mut row = Row { text: String::new(), runs: vec![] };
        let cursor = self.cursor();
        for column in 0..self.term.columns() {
            let at = Point::new(line, Column(column));
            let cell = &self.term.grid()[at];
            let inverse = cell.flags.contains(Flags::INVERSE) != (at == cursor);
            let (fg, bg) = (color(cell.fg), background(cell.bg));
            let (fg, bg) = if inverse { (bg.unwrap_or(rgb(0x111315).into()), Some(fg)) } else { (fg, bg) };
            let c = if cell.c.is_control() { ' ' } else { cell.c };
            row.push(c, fg, bg, cell.flags.contains(Flags::BOLD));
        }
        row
    }
}

impl Row {
    fn push(&mut self, c: char, color: Hsla, background_color: Option<Hsla>, bold: bool) {
        self.text.push(c);
        let weight = if bold { FontWeight::BOLD } else { FontWeight::NORMAL };
        match self.runs.last_mut() {
            Some(run) if run.color == color && run.background_color == background_color && run.font.weight == weight => run.len += c.len_utf8(),
            _ => {
                let mut face = font(FONT);
                face.weight = weight;
                self.runs.push(TextRun { len: c.len_utf8(), font: face, color, background_color, underline: None, strikethrough: None });
            }
        }
    }
}

fn background(value: Color) -> Option<Hsla> {
    (value != Color::Named(NamedColor::Background)).then(|| color(value))
}

fn color(value: Color) -> Hsla {
    let hex = match value {
        Color::Spec(c) => u32::from(c.r) << 16 | u32::from(c.g) << 8 | u32::from(c.b),
        Color::Named(name) => PALETTE.get(name as usize).copied().unwrap_or(FOREGROUND),
        Color::Indexed(i) => indexed(u32::from(i)),
    };
    rgb(hex).into()
}

/// The xterm 256-colour table.
fn indexed(i: u32) -> u32 {
    let level = |v: u32| if v == 0 { 0 } else { 55 + v * 40 };
    match i {
        0..=15 => PALETTE[i as usize],
        16..=231 => level((i - 16) / 36) << 16 | level((i - 16) / 6 % 6) << 8 | level((i - 16) % 6),
        _ => (8 + (i - 232) * 10) * 0x010101,
    }
}
