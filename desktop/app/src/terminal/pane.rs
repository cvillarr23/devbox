//! The task behind one pane: it connects the terminal, passes its output on and connects it again.

use std::time::Duration;

use devbox_client::{Backoff, Error, Gateway, Terminal, TerminalEvent, TerminalSender};
use tokio::sync::mpsc::UnboundedReceiver;
use tokio::sync::watch;
use tokio::time::{Instant, sleep_until};

use super::step::{State, Step, next_step};
use super::views::{Board, Views};
use super::{Session, Shown, Size};
use crate::gateways::{Gateways, Problem};

/// How long a hidden terminal stays connected to a gateway that can't tell when to let it go.
const HIDDEN_LIMIT: Duration = if cfg!(test) {
    Duration::from_millis(200)
} else {
    Duration::from_secs(10)
};

/// What the page asks of its pane.
#[derive(Debug)]
pub enum Command {
    Input(String),
    Resize(Size),
    /// Holds the output back, or lets it come again. The page counts what it still has to draw for each
    /// connection, so one that is over has no say in the next.
    Pause {
        connection: u32,
        paused: bool,
    },
    /// Ends the pane, and tells the page why.
    LeaveOut,
}

/// The pane is closed.
struct Closed;

/// A terminal that is open.
struct Opened {
    terminal: Terminal,
    /// Whether the gateway closes it, once it is hidden, when another viewer wants the session.
    has_viewer: bool,
}

/// Why a connection is over, and how long it held.
#[derive(Default)]
struct Lost {
    held: Duration,
    problem: Option<Problem>,
}

/// When a terminal that was lost is tried again.
#[derive(Default)]
struct Retry {
    backoff: Backoff,
    at: Option<Instant>,
}

impl Retry {
    fn lost(&mut self, held: Duration) {
        self.backoff.failed(held);
        self.at = Some(Instant::now() + self.backoff.delay());
    }

    fn is_waiting(&self) -> bool {
        self.at.is_some_and(|at| Instant::now() < at)
    }
}

pub struct Pane {
    id: u32,
    gateways: Gateways,
    views: Views,
    session: Session,
    size: Size,
    commands: UnboundedReceiver<Command>,
    changes: watch::Receiver<()>,
    board: watch::Receiver<Board>,
    show: Box<dyn Fn(Shown) + Send>,
    told: Option<State>,
    connection: u32,
}

impl Pane {
    pub fn new(
        id: u32,
        gateways: Gateways,
        views: Views,
        session: Session,
        size: Size,
        commands: UnboundedReceiver<Command>,
        show: impl Fn(Shown) + Send + 'static,
    ) -> Self {
        Self {
            id,
            changes: gateways.changes(),
            board: views.changes(),
            gateways,
            views,
            session,
            size,
            commands,
            show: Box::new(show),
            told: None,
            connection: 0,
        }
    }

    /// Until the session ends or the page closes the pane.
    pub async fn run(mut self) {
        let _ = self.stay_connected().await;
    }

    async fn stay_connected(&mut self) -> Result<(), Closed> {
        let mut retry = Retry::default();
        loop {
            match self.next_step() {
                Step::Stop(state) => {
                    self.tell(state);
                    return Ok(());
                }
                Step::Wait(state) => {
                    // What it waited for is a better sign than the time that passed.
                    retry.at = None;
                    self.tell(state);
                    self.wait(None).await?;
                }
                Step::Connect if retry.is_waiting() => self.wait(retry.at).await?,
                Step::Connect => {
                    let lost = self.connect().await?;
                    retry.lost(lost.held);
                    self.tell(State::Retrying {
                        problem: lost.problem,
                    });
                }
            }
        }
    }

    /// Marks the changes as seen first, so that one which comes while this reads ends the next wait.
    fn next_step(&mut self) -> Step {
        self.changes.mark_unchanged();
        self.board.mark_unchanged();
        let Session { gateway, uid } = &self.session;
        let listed = self.gateways.listed(gateway, uid);
        let may_connect = self
            .views
            .may_connect(&self.gateways, self.id, &self.session);
        next_step(listed, may_connect)
    }

    /// Until the list or what is shown changes or, when there is one, until `at`.
    async fn wait(&mut self, at: Option<Instant>) -> Result<(), Closed> {
        loop {
            tokio::select! {
                () = until(at) => return Ok(()),
                _ = self.changes.changed() => return Ok(()),
                _ = self.board.changed() => return Ok(()),
                command = self.commands.recv() => self.keep(command)?,
            }
        }
    }

    /// Takes a command while nothing is connected. What is typed then is lost, as the page shows.
    fn keep(&mut self, command: Option<Command>) -> Result<(), Closed> {
        match command.ok_or(Closed)? {
            Command::Resize(size) => self.size = size,
            Command::LeaveOut => return Err(self.leave_out()),
            Command::Input(_) | Command::Pause { .. } => {}
        }
        Ok(())
    }

    fn leave_out(&mut self) -> Closed {
        self.tell(State::LeftOut);
        Closed
    }

    /// Opens the terminal and follows it to its end.
    async fn connect(&mut self) -> Result<Lost, Closed> {
        let Some(client) = self.gateways.client(&self.session.gateway) else {
            return Ok(Lost::default());
        };
        self.tell(State::Connecting);
        let open = match self.open(client).await? {
            Ok(opened) => opened,
            Err(error) => {
                return Ok(Lost {
                    problem: Some(error.into()),
                    ..Lost::default()
                });
            }
        };
        self.connection += 1;
        self.tell(State::Open {
            connection: self.connection,
        });
        let opened = Instant::now();
        let error = self.follow(open).await?;
        Ok(Lost {
            held: opened.elapsed(),
            problem: error.map(Problem::from),
        })
    }

    /// The pane may get another size, or be closed, while the gateway answers.
    async fn open(&mut self, client: Gateway) -> Result<Result<Opened, Error>, Closed> {
        let size = self.size;
        let (views, gateways, session) = (
            self.views.clone(),
            self.gateways.clone(),
            self.session.clone(),
        );
        let opening = async {
            let viewer = views.viewer(&gateways, &session.gateway, &client).await?;
            let (columns, rows) = (size.columns, size.rows);
            let terminal = client.terminal(&session.uid, columns, rows, viewer.as_deref());
            Ok::<_, Error>(Opened {
                terminal: terminal.await?,
                has_viewer: viewer.is_some(),
            })
        };
        tokio::pin!(opening);
        let opened = loop {
            tokio::select! {
                opened = &mut opening => break opened,
                command = self.commands.recv() => self.keep(command)?,
            }
        };
        if let Ok(open) = &opened
            && self.size != size
        {
            resize(&open.terminal.sender(), self.size);
        }
        Ok(opened)
    }

    /// Passes everything on until the terminal is over. Gives the error, if that is why.
    async fn follow(&mut self, open: Opened) -> Result<Option<Error>, Closed> {
        let Opened {
            mut terminal,
            has_viewer,
        } = open;
        let sender = terminal.sender();
        let mut hidden_until = None;
        loop {
            // It is over at the time that was set first, however often something else changes.
            hidden_until = if has_viewer || self.views.is_shown(self.id) {
                None
            } else {
                hidden_until.or_else(|| Some(Instant::now() + HIDDEN_LIMIT))
            };
            tokio::select! {
                event = terminal.next() => match event {
                    Some(TerminalEvent::Output(bytes)) => (self.show)(Shown::Output(bytes.into())),
                    Some(TerminalEvent::Closed { .. }) | None => return Ok(None),
                    Some(TerminalEvent::Failed(error)) => return Ok(Some(error)),
                    Some(_) => {}
                },
                command = self.commands.recv() => self.pass_on(command.ok_or(Closed)?, &sender)?,
                () = until(hidden_until) => return Ok(None),
                _ = self.board.changed() => {}
                _ = self.changes.changed() => {
                    // Its token is gone from the app, so its terminals must be too.
                    if self.next_step() == Step::Stop(State::Removed) {
                        return Ok(None);
                    }
                }
            }
        }
    }

    /// A terminal that is over refuses these, and says so itself as its last event.
    fn pass_on(&mut self, command: Command, terminal: &TerminalSender) -> Result<(), Closed> {
        match command {
            Command::LeaveOut => return Err(self.leave_out()),
            Command::Input(text) => {
                let _ = terminal.input(text);
            }
            Command::Resize(size) => {
                self.size = size;
                resize(terminal, size);
            }
            Command::Pause { connection, .. } if connection != self.connection => {}
            Command::Pause { paused: true, .. } => {
                let _ = terminal.pause();
            }
            Command::Pause { paused: false, .. } => {
                let _ = terminal.resume();
            }
        }
        Ok(())
    }

    fn tell(&mut self, state: State) {
        if self.told.as_ref() != Some(&state) {
            (self.show)(Shown::State(state.clone()));
            self.told = Some(state);
        }
    }
}

/// Forever without a time.
async fn until(at: Option<Instant>) {
    match at {
        Some(at) => sleep_until(at).await,
        None => std::future::pending().await,
    }
}

fn resize(terminal: &TerminalSender, size: Size) {
    let _ = terminal.resize(size.columns, size.rows);
}
