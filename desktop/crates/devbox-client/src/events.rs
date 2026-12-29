//! `GET /api/events`: every session of a gateway, as it changes.

use std::collections::BTreeMap;
use std::future::Future;
use std::time::Duration;

use serde::de::DeserializeOwned;
use serde_json::{Map, Value};
use tokio::sync::mpsc;
use tokio::task::JoinHandle;
use tokio::time::{Instant, sleep, timeout};

use crate::backoff::Backoff;
use crate::error::Error;
use crate::gateway::{Gateway, StreamBody};
use crate::model::{ActionEvent, AttentionEvent, LinkEvent, Node};
use crate::sse::{Parser, RawEvent};

const OPEN_TIMEOUT: Duration = Duration::from_secs(30);
/// The gateway pings every 25 seconds. Two missing pings are a dead connection.
const SILENCE: Duration = Duration::from_secs(50);
/// How many events wait for a slow reader before the stream stops reading.
const QUEUE: usize = 64;

/// What [`Events::next`] gives.
#[derive(Clone, Debug, PartialEq)]
#[non_exhaustive]
pub enum Event {
    /// The connection itself changed.
    Connection(StreamStatus),
    /// Every session there is. It replaces everything known before, and every connection starts with one. A
    /// gateway that just started can send an empty one, and then its sessions as a patch.
    Snapshot {
        rev: u64,
        nodes: BTreeMap<String, Node>,
    },
    /// The sessions that changed, whole. `None` is one that ended.
    Patch {
        rev: u64,
        nodes: BTreeMap<String, Option<Node>>,
    },
    /// Somebody answered a prompt.
    Action(ActionEvent),
    /// A link to claim with [`Gateway::claim_link`].
    Link(LinkEvent),
    /// A session started to need the user.
    Attention(AttentionEvent),
}

/// How the stream's connection is.
#[derive(Clone, Debug, PartialEq)]
#[non_exhaustive]
pub enum StreamStatus {
    Connecting,
    Connected,
    /// The connection failed or ended with `error`. The next attempt follows after 1 to 30 seconds.
    Reconnecting {
        attempt: u32,
        error: Error,
    },
    /// The credential is wrong. The stream ends.
    Unauthorized,
    /// The gateway is too old to have this stream. The stream ends.
    MissingFeature,
}

/// The event stream of one gateway. Dropping it closes the connection.
#[derive(Debug)]
pub struct Events {
    events: mpsc::Receiver<Event>,
    task: JoinHandle<()>,
}

impl Events {
    /// The next event, or `None` after [`StreamStatus::Unauthorized`] or [`StreamStatus::MissingFeature`].
    /// Then only a new stream tries again.
    pub async fn next(&mut self) -> Option<Event> {
        self.events.recv().await
    }

    fn open(source: impl Source) -> Self {
        let (sender, events) = mpsc::channel(QUEUE);
        let task = tokio::spawn(async move {
            let _ = run(source, sender).await;
        });
        Self { events, task }
    }
}

impl Drop for Events {
    fn drop(&mut self) {
        self.task.abort();
    }
}

impl Gateway {
    /// Follows every session. It returns at once and connects in the background, again and again until the
    /// caller drops it, so it must be called in a tokio runtime.
    pub fn events(&self) -> Events {
        Events::open(self.clone())
    }
}

/// Where the bytes come from. The tests have one without a network, so that tokio can skip the waits.
trait Source: Send + Sync + 'static {
    type Body: Body;
    fn open(&self) -> impl Future<Output = Result<Self::Body, Error>> + Send;
}

trait Body: Send {
    /// The next bytes, or `None` at the end.
    fn read(&mut self) -> impl Future<Output = Result<Option<Vec<u8>>, Error>> + Send;
}

impl Source for Gateway {
    type Body = StreamBody;

    async fn open(&self) -> Result<StreamBody, Error> {
        // The gateway may come back as another version, with other features.
        self.remember(None);
        self.open_stream(self.url(&["api", "events"])?).await
    }
}

impl Body for StreamBody {
    async fn read(&mut self) -> Result<Option<Vec<u8>>, Error> {
        self.chunk().await
    }
}

/// Nobody reads the events any more.
struct Closed;

async fn send(events: &mpsc::Sender<Event>, event: Event) -> Result<(), Closed> {
    events.send(event).await.map_err(|_| Closed)
}

/// Connects and reads until the gateway refuses for good.
async fn run(source: impl Source, events: mpsc::Sender<Event>) -> Result<(), Closed> {
    let status = |status| send(&events, Event::Connection(status));
    let mut backoff = Backoff::default();
    status(StreamStatus::Connecting).await?;
    loop {
        let (error, held) = match open(&source).await {
            Ok(body) => {
                status(StreamStatus::Connected).await?;
                let connected = Instant::now();
                (read(body, &events).await?, connected.elapsed())
            }
            Err(error) => (error, Duration::ZERO),
        };
        match error {
            Error::Unauthorized => return status(StreamStatus::Unauthorized).await,
            Error::NotFound { .. } => return status(StreamStatus::MissingFeature).await,
            error => {
                let attempt = backoff.failed(held);
                status(StreamStatus::Reconnecting { attempt, error }).await?;
                sleep(backoff.delay()).await;
            }
        }
    }
}

async fn open<S: Source>(source: &S) -> Result<S::Body, Error> {
    let timed_out = |_| Error::network("timed out");
    timeout(OPEN_TIMEOUT, source.open())
        .await
        .map_err(timed_out)?
}

/// Passes the events on until the connection ends, and gives the reason.
async fn read(mut body: impl Body, events: &mpsc::Sender<Event>) -> Result<Error, Closed> {
    let mut parser = Parser::default();
    loop {
        let bytes = match timeout(SILENCE, body.read()).await {
            Ok(Ok(Some(bytes))) => bytes,
            Ok(Ok(None)) => return Ok(Error::network("the gateway closed the stream")),
            Ok(Err(error)) => return Ok(error),
            Err(_) => return Ok(Error::network("the gateway went silent")),
        };
        for event in parser.push(&bytes).iter().filter_map(decode) {
            send(events, event).await?;
        }
    }
}

/// `None` for an event that this crate doesn't know or can't read.
fn decode(raw: &RawEvent) -> Option<Event> {
    let data = &raw.data;
    match raw.name.as_str() {
        "snapshot" => {
            let (rev, nodes) = decode_nodes(data)?;
            let nodes = nodes
                .into_iter()
                .filter_map(|(name, node)| Some((name, node?)));
            Some(Event::Snapshot {
                rev,
                nodes: nodes.collect(),
            })
        }
        "patch" => decode_nodes(data).map(|(rev, nodes)| Event::Patch { rev, nodes }),
        "action" => decode_as(data).map(Event::Action),
        "link" => decode_as(data).map(Event::Link),
        "attention" => decode_as(data).map(Event::Attention),
        _ => None,
    }
}

fn decode_as<T: DeserializeOwned>(data: &str) -> Option<T> {
    serde_json::from_str(data).ok()
}

/// The nodes by name. One that can't be read is left out alone, so it never hides the others.
fn decode_nodes(data: &str) -> Option<(u64, BTreeMap<String, Option<Node>>)> {
    let mut data: Map<String, Value> = decode_as(data)?;
    let rev = data.get("rev").and_then(Value::as_u64).unwrap_or(0);
    let Some(Value::Object(sent)) = data.remove("nodes") else {
        return None;
    };
    let nodes = sent.into_iter().filter_map(|(name, node)| match node {
        Value::Null => Some((name, None)),
        node => {
            let node = serde_json::from_value(node).ok()?;
            Some((name, Some(node)))
        }
    });
    Some((rev, nodes.collect()))
}

#[cfg(test)]
mod tests {
    use std::collections::VecDeque;
    use std::sync::Mutex;

    use super::*;
    use crate::testing::serve;

    const EMPTY: &str = "event: snapshot\ndata: {\"rev\": 1, \"nodes\": {}}\n\n";

    /// What one connection does: the chunks it gives, each after a wait, and whether it then ends or hangs.
    struct Script {
        chunks: VecDeque<(Duration, &'static str)>,
        ends: bool,
    }

    impl Body for Script {
        async fn read(&mut self) -> Result<Option<Vec<u8>>, Error> {
            match self.chunks.pop_front() {
                Some((wait, chunk)) => {
                    sleep(wait).await;
                    Ok(Some(chunk.into()))
                }
                None if self.ends => Ok(None),
                None => std::future::pending().await,
            }
        }
    }

    struct Scripts(Mutex<VecDeque<Result<Script, Error>>>);

    impl Source for Scripts {
        type Body = Script;

        async fn open(&self) -> Result<Script, Error> {
            let next = self.0.lock().unwrap().pop_front();
            next.unwrap_or(Err(Error::Unauthorized))
        }
    }

    fn script(chunks: &[(u64, &'static str)], ends: bool) -> Result<Script, Error> {
        let chunks = chunks.iter().map(|(s, c)| (Duration::from_secs(*s), *c));
        Ok(Script {
            chunks: chunks.collect(),
            ends,
        })
    }

    /// Every event of these connections, then of one that is unauthorized, with the seconds it came at.
    async fn all(scripts: Vec<Result<Script, Error>>) -> Vec<(f64, Event)> {
        let start = Instant::now();
        let mut events = Events::open(Scripts(Mutex::new(scripts.into())));
        let mut all = Vec::new();
        while let Some(event) = events.next().await {
            all.push((start.elapsed().as_secs_f64(), event));
        }
        all
    }

    fn attempts(events: &[(f64, Event)]) -> Vec<u32> {
        let attempt = |(_, event): &(f64, Event)| match event {
            Event::Connection(StreamStatus::Reconnecting { attempt, .. }) => Some(*attempt),
            _ => None,
        };
        events.iter().filter_map(attempt).collect()
    }

    #[tokio::test(start_paused = true)]
    async fn fifty_silent_seconds_reconnect() {
        // The pings at 25 and 74 seconds keep it alive; nothing comes after the second.
        let events = all(vec![script(
            &[(0, EMPTY), (25, ": ping\n\n"), (49, ": ping\n\n")],
            false,
        )])
        .await;
        let lost = events.iter().find_map(|(at, event)| match event {
            Event::Connection(StreamStatus::Reconnecting { error, .. }) => {
                Some((*at, error.clone()))
            }
            _ => None,
        });
        let (at, error) = lost.unwrap();
        assert!((124.0..124.1).contains(&at), "{at}");
        assert_eq!(error, Error::network("the gateway went silent"));
    }

    #[tokio::test(start_paused = true)]
    async fn every_connection_starts_with_a_snapshot() {
        let events = all(vec![
            script(&[(0, EMPTY)], true),
            script(&[(0, EMPTY)], true),
        ])
        .await;
        let kinds: Vec<&str> = events
            .iter()
            .map(|(_, event)| match event {
                Event::Connection(StreamStatus::Connecting) => "connecting",
                Event::Connection(StreamStatus::Connected) => "connected",
                Event::Connection(StreamStatus::Reconnecting { .. }) => "reconnecting",
                Event::Connection(StreamStatus::Unauthorized) => "unauthorized",
                Event::Snapshot { .. } => "snapshot",
                _ => "other",
            })
            .collect();
        let expected = "connecting connected snapshot reconnecting connected snapshot reconnecting unauthorized";
        assert_eq!(kinds.join(" "), expected);
    }

    #[tokio::test(start_paused = true)]
    async fn the_count_starts_again_after_a_connection_that_held() {
        let full = || Err(Error::from_answer(503, "too many streams"));
        let held = script(&[(0, EMPTY), (30, ": ping\n\n")], true);
        let short = script(&[(0, EMPTY)], true);
        let events = all(vec![full(), full(), short, held, full()]).await;
        assert_eq!(attempts(&events), [1, 2, 3, 1, 2]);
    }

    #[tokio::test(start_paused = true)]
    async fn an_old_gateway_ends_the_stream() {
        let events = all(vec![Err(Error::NotFound { successor: None })]).await;
        let last = &events.last().unwrap().1;
        assert_eq!(*last, Event::Connection(StreamStatus::MissingFeature));
    }

    #[test]
    fn unknown_events_and_unreadable_ones_are_skipped() {
        let raw = |name: &str, data: &str| {
            decode(&RawEvent {
                name: name.to_owned(),
                data: data.to_owned(),
            })
        };
        assert_eq!(raw("weather", "{}"), None);
        assert_eq!(raw("snapshot", "not json"), None);
        assert_eq!(raw("patch", "{\"rev\": 2}"), None);
    }

    #[test]
    fn one_bad_node_does_not_hide_the_others() {
        let data = r#"{"rev": 7, "new": 1, "nodes": {"a": {"uid": "u1", "mood": "good"}, "b": 5, "c": null}}"#;
        let (rev, nodes) = decode_nodes(data).unwrap();
        assert_eq!(rev, 7);
        assert_eq!(nodes.keys().collect::<Vec<_>>(), ["a", "c"]);
        assert_eq!(nodes["a"].as_ref().unwrap().uid, "u1");
        assert_eq!(nodes["c"], None);
    }

    #[tokio::test]
    async fn a_web_page_is_not_a_stream() {
        let server = serve(vec![(200, "<html></html>".to_owned())]).await;
        let mut events = server.gateway.events();
        events.next().await;
        let error = Error::NotAGateway;
        let expected = StreamStatus::Reconnecting { attempt: 1, error };
        assert_eq!(events.next().await, Some(Event::Connection(expected)));
    }
}
