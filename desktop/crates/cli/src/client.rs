//! The command's side of the socket.

use std::io::{self, BufRead, BufReader, ErrorKind, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;

use serde::de::DeserializeOwned;
use serde_json::{Value, json};

use crate::protocol::{
    Answer, Call, Code, Failure, Gateway, Gateways, Nothing, Session, SessionFilter, Sessions,
};

/// Longer than the app takes for its slowest answer.
const WAIT: Duration = Duration::from_secs(10);

/// The running app.
#[derive(Debug)]
pub struct App {
    stream: BufReader<UnixStream>,
}

impl App {
    pub fn connect(socket: PathBuf) -> Result<Self, Failure> {
        let stream = UnixStream::connect(&socket).map_err(|error| unreachable(&error))?;
        for set in [UnixStream::set_read_timeout, UnixStream::set_write_timeout] {
            set(&stream, Some(WAIT)).map_err(|error| lost(&error))?;
        }
        Ok(Self {
            stream: BufReader::new(stream),
        })
    }

    pub fn ask(&mut self, call: &Call) -> Result<Value, Failure> {
        let line = self.exchange(call).map_err(|error| lost(&error))?;
        let answer: Answer = serde_json::from_str(&line).map_err(|error| garbled(&error))?;
        match answer.error {
            Some(failure) => Err(failure),
            None => Ok(answer.result.unwrap_or_default()),
        }
    }

    pub fn gateways(&mut self) -> Result<Vec<Gateway>, Failure> {
        let answer: Gateways = self.read(&Call::Gateways(Nothing {}))?;
        Ok(answer.gateways)
    }

    /// Those of the gateway with this id.
    pub fn sessions(&mut self, gateway: &str) -> Result<Vec<Session>, Failure> {
        let gateway = Some(gateway.to_owned());
        let answer: Sessions = self.read(&Call::Sessions(SessionFilter { gateway }))?;
        Ok(answer.sessions)
    }

    fn read<T: DeserializeOwned>(&mut self, call: &Call) -> Result<T, Failure> {
        serde_json::from_value(self.ask(call)?).map_err(|error| garbled(&error))
    }

    fn exchange(&mut self, call: &Call) -> io::Result<String> {
        let mut request = json!(call);
        request["id"] = json!(1);
        self.stream
            .get_mut()
            .write_all(format!("{request}\n").as_bytes())?;
        let mut line = String::new();
        match self.stream.read_line(&mut line)? {
            0 => Err(ErrorKind::UnexpectedEof.into()),
            _ => Ok(line),
        }
    }
}

fn unreachable(error: &io::Error) -> Failure {
    let message = match error.kind() {
        // A socket that is left from an app that crashed refuses.
        ErrorKind::NotFound | ErrorKind::ConnectionRefused => {
            "Devbox Desktop is not running, or it runs without a control socket".to_owned()
        }
        ErrorKind::PermissionDenied => {
            "permission denied: only the user who runs Devbox Desktop can control it".to_owned()
        }
        _ => format!("can't reach Devbox Desktop: {error}"),
    };
    Failure::new(Code::NotRunning, message)
}

fn lost(error: &io::Error) -> Failure {
    let message = match error.kind() {
        ErrorKind::WouldBlock | ErrorKind::TimedOut => {
            format!("Devbox Desktop didn't answer in {} s", WAIT.as_secs())
        }
        _ => format!("Devbox Desktop closed the connection: {error}"),
    };
    Failure::new(Code::NotRunning, message)
}

fn garbled(error: &serde_json::Error) -> Failure {
    let message = format!("Devbox Desktop answered what this command can't read: {error}");
    Failure::new(Code::Other, message)
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::os::unix::net::UnixListener;
    use std::thread;

    use uuid::Uuid;

    use super::*;

    /// A new folder, which goes away at the end. Its name is short, as a socket's path must be.
    struct Folder(PathBuf);

    impl Folder {
        fn new() -> Self {
            let name = Uuid::new_v4().simple().to_string();
            let folder = std::env::temp_dir().join(format!("dbx-{}", &name[..12]));
            fs::create_dir(&folder).unwrap();
            Self(folder)
        }

        /// An app that gives ANSWER to its first request, and returns that request.
        fn app(&self, answer: &'static str) -> (App, thread::JoinHandle<Value>) {
            let socket = self.0.join("s");
            let listener = UnixListener::bind(&socket).unwrap();
            let request = thread::spawn(move || {
                let mut stream = BufReader::new(listener.accept().unwrap().0);
                let mut line = String::new();
                stream.read_line(&mut line).unwrap();
                stream.get_mut().write_all(answer.as_bytes()).unwrap();
                serde_json::from_str(&line).unwrap()
            });
            (App::connect(socket).unwrap(), request)
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    const PING: Call = Call::Ping(Nothing {});

    #[test]
    fn a_call_is_one_line_and_its_result_comes_back() {
        let folder = Folder::new();
        let (mut app, request) = folder.app("{\"id\": 1, \"ok\": true, \"result\": {\"a\": 1}}\n");
        assert_eq!(app.ask(&PING).unwrap(), json!({"a": 1}));
        let sent = json!({"id": 1, "method": "system.ping", "params": {}});
        assert_eq!(request.join().unwrap(), sent);
    }

    #[test]
    fn a_refusal_and_a_lost_connection_are_errors() {
        let folder = Folder::new();
        let refusal = "{\"id\": 1, \"ok\": false, \"error\": {\"code\": \"not-found\", \"message\": \"No\"}}\n";
        let (mut app, _) = folder.app(refusal);
        let expected = Failure::new(Code::NotFound, "No");
        assert_eq!(app.ask(&PING).unwrap_err(), expected);

        let folder = Folder::new();
        let (mut app, _) = folder.app("");
        assert_eq!(app.ask(&PING).unwrap_err().code, Code::NotRunning);
    }

    #[test]
    fn an_app_that_does_not_run_is_named() {
        let folder = Folder::new();
        let left = folder.0.join("left");
        drop(UnixListener::bind(&left).unwrap());
        for socket in [folder.0.join("none"), left] {
            let failure = App::connect(socket).unwrap_err();
            assert_eq!(failure.code, Code::NotRunning);
            assert!(failure.message.contains("not running"));
        }
    }
}
