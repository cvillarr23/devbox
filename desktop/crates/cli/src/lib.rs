//! The `devbox-desktop` command: it asks the running app over the app's control socket. The app has the
//! server's side in `app/src/control.rs` and shares [`protocol`] and [`path`] with it.
//! `docs/control.md` describes both for the people who write scripts.

mod args;
mod client;
pub mod path;
pub mod protocol;
mod resolve;
mod text;

use std::ffi::OsString;
use std::io::{self, Write};
use std::process::ExitCode;

use clap::Parser;
use clap::error::ErrorKind;
use serde_json::{Value, json};

use args::{Args, Command};
use client::App;
use protocol::Failure;

/// The app refused, or it isn't running.
const REFUSED: u8 = 1;
/// The command was written wrong.
const USAGE: u8 = 2;

/// Runs the command in ARGS, which start with the program's name. `None` when there is no command: then the
/// program is the app.
pub fn run(args: impl IntoIterator<Item = OsString>) -> Option<ExitCode> {
    let args: Vec<OsString> = args.into_iter().collect();
    if args.len() < 2 {
        return None;
    }
    Some(match Args::try_parse_from(args) {
        Ok(args) => answer(&args),
        Err(error) => explain(&error),
    })
}

/// Help and the version come as errors too, and are none.
fn explain(error: &clap::Error) -> ExitCode {
    let _ = error.print();
    match error.kind() {
        ErrorKind::DisplayHelp | ErrorKind::DisplayVersion => ExitCode::SUCCESS,
        _ => ExitCode::from(USAGE),
    }
}

fn answer(args: &Args) -> ExitCode {
    match ask(&args.command) {
        Ok(result) => {
            print(&shown(args, &result));
            ExitCode::SUCCESS
        }
        Err(failure) if args.json => {
            print(&json!({ "error": failure }).to_string());
            ExitCode::from(REFUSED)
        }
        Err(failure) => {
            eprintln!("devbox-desktop: {}", text::plain(&failure.message));
            ExitCode::from(REFUSED)
        }
    }
}

fn ask(command: &Command) -> Result<Value, Failure> {
    let mut app = App::connect(path::socket()?)?;
    let call = command.call(&mut app)?;
    app.ask(&call)
}

fn shown(args: &Args, result: &Value) -> String {
    match args.json {
        true => result.to_string(),
        false => text::text(&args.command, result),
    }
}

/// A reader that stops early, such as `head`, is no error.
fn print(text: &str) {
    let _ = writeln!(io::stdout(), "{text}");
}
