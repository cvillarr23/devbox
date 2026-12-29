//! The task behind one pane: it connects the terminal, passes its output on and connects it again.

use std::time::Duration;

use devbox_client::{Backoff, Error, Gateway, Terminal, TerminalEvent, TerminalSender};
use tokio::sync::mpsc::UnboundedReceiver;
use tokio::sync::watch;
use tokio::time::{Instant, sleep_until};

use super::step::{State, Step, next_step};
use super::{Session, Shown, Size};
use crate::gateways::{Gateways, Problem};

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
}

/// The page closed the pane.
struct Closed;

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
    gateways: Gateways,
    session: Session,
    size: Size,
    commands: UnboundedReceiver<Command>,
    changes: watch::Receiver<()>,
    show: Box<dyn Fn(Shown) + Send>,
    told: Option<State>,
    connection: u32,
}

impl Pane {
    pub fn new(
        gateways: Gateways,
        session: Session,
        size: Size,
        commands: UnboundedReceiver<Command>,
        show: impl Fn(Shown) + Send + 'static,
    ) -> Self {
        Self {
            changes: gateways.changes(),
            gateways,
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
        self.changes.borrow_and_update();
        next_step(
            self.gateways
                .listed(&self.session.gateway, &self.session.uid),
        )
    }

    /// Until the list changes or, when there is one, until `at`.
    async fn wait(&mut self, at: Option<Instant>) -> Result<(), Closed> {
        let timer = async {
            match at {
                Some(at) => sleep_until(at).await,
                None => std::future::pending().await,
            }
        };
        tokio::pin!(timer);
        loop {
            tokio::select! {
                () = &mut timer => return Ok(()),
                _ = self.changes.changed() => return Ok(()),
                command = self.commands.recv() => self.keep(command.ok_or(Closed)?),
            }
        }
    }

    /// Takes a command while nothing is connected. What is typed then is lost, as the page shows.
    fn keep(&mut self, command: Command) {
        if let Command::Resize(size) = command {
            self.size = size;
        }
    }

    /// Opens the terminal and follows it to its end.
    async fn connect(&mut self) -> Result<Lost, Closed> {
        let Some(client) = self.gateways.client(&self.session.gateway) else {
            return Ok(Lost::default());
        };
        self.tell(State::Connecting);
        let terminal = match self.open(client).await? {
            Ok(terminal) => terminal,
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
        let error = self.follow(terminal).await?;
        Ok(Lost {
            held: opened.elapsed(),
            problem: error.map(Problem::from),
        })
    }

    /// The pane may get another size, or be closed, while the gateway answers.
    async fn open(&mut self, client: Gateway) -> Result<Result<Terminal, Error>, Closed> {
        let (uid, size) = (self.session.uid.clone(), self.size);
        let opening = client.terminal(&uid, size.columns, size.rows, None);
        tokio::pin!(opening);
        let opened = loop {
            tokio::select! {
                opened = &mut opening => break opened,
                command = self.commands.recv() => self.keep(command.ok_or(Closed)?),
            }
        };
        if let Ok(terminal) = &opened
            && self.size != size
        {
            resize(&terminal.sender(), self.size);
        }
        Ok(opened)
    }

    /// Passes everything on until the terminal is over. Gives the error, if that is why.
    async fn follow(&mut self, mut terminal: Terminal) -> Result<Option<Error>, Closed> {
        let sender = terminal.sender();
        loop {
            tokio::select! {
                event = terminal.next() => match event {
                    Some(TerminalEvent::Output(bytes)) => (self.show)(Shown::Output(bytes.into())),
                    Some(TerminalEvent::Closed { .. }) | None => return Ok(None),
                    Some(TerminalEvent::Failed(error)) => return Ok(Some(error)),
                    Some(_) => {}
                },
                command = self.commands.recv() => self.pass_on(command.ok_or(Closed)?, &sender),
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
    fn pass_on(&mut self, command: Command, terminal: &TerminalSender) {
        match command {
            Command::Input(text) => {
                let _ = terminal.input(text);
            }
            Command::Resize(size) if size == self.size => {}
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
    }

    fn tell(&mut self, state: State) {
        if self.told.as_ref() != Some(&state) {
            (self.show)(Shown::State(state.clone()));
            self.told = Some(state);
        }
    }
}

fn resize(terminal: &TerminalSender, size: Size) {
    let _ = terminal.resize(size.columns, size.rows);
}
