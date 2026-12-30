//! Asks the page, which has the layout. The page subscribes once and answers each question by its number.

use std::collections::HashMap;
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use devbox_desktop_cli::protocol::{Call, Code, Failure};
use serde::Serialize;
use serde_json::Value;
use tauri::State;
use tauri::ipc::Channel;
use tokio::sync::oneshot;
use tokio::time::timeout;

/// A page that takes longer hangs.
const WAIT: Duration = Duration::from_secs(5);

/// What the page is asked.
#[derive(Clone, Debug, Serialize)]
pub struct Question {
    id: u64,
    #[serde(flatten)]
    call: Call,
}

/// The page's answer, when it comes.
pub type Replied = Pin<Box<dyn Future<Output = Result<Value, Failure>> + Send>>;

type Outcome = Result<Value, Failure>;
type Listener = Box<dyn Fn(Question) -> bool + Send>;

#[derive(Default)]
pub struct Page(Arc<Mutex<Questions>>);

#[derive(Default)]
struct Questions {
    /// To the page, once it listens. False when it is gone.
    send: Option<Listener>,
    waiting: HashMap<u64, oneshot::Sender<Outcome>>,
    last: u64,
}

impl Page {
    /// A page that loads again takes the place of the one before, whose questions stay without an answer.
    fn listen(&self, send: impl Fn(Question) -> bool + Send + 'static) {
        let mut questions = self.0.lock().unwrap();
        questions.waiting.clear();
        questions.send = Some(Box::new(send));
    }

    /// One that comes too late has no question left, and is dropped.
    fn reply(&self, id: u64, outcome: Outcome) {
        if let Some(asked) = self.0.lock().unwrap().waiting.remove(&id) {
            let _ = asked.send(outcome);
        }
    }

    pub fn ask(&self, call: &Call) -> Replied {
        let sent = self.0.lock().unwrap().send(call);
        let questions = self.0.clone();
        Box::pin(async move {
            let (id, answer) = sent.ok_or_else(not_ready)?;
            match timeout(WAIT, answer).await {
                Ok(Ok(outcome)) => outcome,
                Ok(Err(_)) => Err(not_ready()),
                Err(_) => {
                    questions.lock().unwrap().waiting.remove(&id);
                    let message = "the window didn't answer";
                    Err(Failure::new(Code::Timeout, message))
                }
            }
        })
    }
}

impl Questions {
    /// The question's number and where its answer comes, or `None` without a page.
    fn send(&mut self, call: &Call) -> Option<(u64, oneshot::Receiver<Outcome>)> {
        let send = self.send.as_ref()?;
        let id = self.last + 1;
        let call = call.clone();
        if !send(Question { id, call }) {
            return None;
        }
        self.last = id;
        let (sender, answer) = oneshot::channel();
        self.waiting.insert(id, sender);
        Some((id, answer))
    }
}

fn not_ready() -> Failure {
    Failure::new(Code::NotReady, "the window has not loaded yet: try again")
}

/// Sends the page each question about its panes.
#[tauri::command]
pub async fn control_watch(page: State<'_, Page>, channel: Channel<Question>) -> Result<(), ()> {
    page.listen(move |question| channel.send(question).is_ok());
    Ok(())
}

/// The page's answer to one question: a result, or an error.
#[tauri::command]
pub async fn control_reply(
    page: State<'_, Page>,
    id: u64,
    result: Option<Value>,
    error: Option<Failure>,
) -> Result<(), ()> {
    let outcome = error.map_or_else(|| Ok(result.unwrap_or_default()), Err);
    page.reply(id, outcome);
    Ok(())
}

#[cfg(test)]
mod tests {
    use devbox_desktop_cli::protocol::Nothing;
    use serde_json::json;
    use tokio::sync::mpsc;

    use super::*;

    const PANES: Call = Call::Panes(Nothing {});

    fn code(outcome: Outcome) -> Code {
        outcome.unwrap_err().code
    }

    #[tokio::test]
    async fn each_answer_goes_to_its_question() {
        let page = Page::default();
        let (sender, mut asked) = mpsc::unbounded_channel();
        page.listen(move |question| sender.send(question).is_ok());
        let (first, second) = (page.ask(&PANES), page.ask(&PANES));
        let ids = [asked.recv().await.unwrap(), asked.recv().await.unwrap()].map(|q| q.id);
        page.reply(ids[1], Ok(json!("second")));
        page.reply(ids[0], Ok(json!("first")));
        page.reply(99, Ok(json!("nobody's")));
        assert_eq!(first.await.unwrap(), "first");
        assert_eq!(second.await.unwrap(), "second");
    }

    #[test]
    fn a_question_is_the_call_with_a_number() {
        let question = json!(Question { id: 4, call: PANES });
        let expected = json!({"id": 4, "method": "pane.list", "params": {}});
        assert_eq!(question, expected);
    }

    #[tokio::test]
    async fn a_page_that_is_not_there_yet_is_not_ready() {
        let page = Page::default();
        assert_eq!(code(page.ask(&PANES).await), Code::NotReady);
        page.listen(|_| true);
        let asked = page.ask(&PANES);
        page.listen(|_| false);
        assert_eq!(code(asked.await), Code::NotReady);
        assert_eq!(code(page.ask(&PANES).await), Code::NotReady);
    }

    #[tokio::test(start_paused = true)]
    async fn a_page_that_hangs_is_given_up() {
        let page = Page::default();
        page.listen(|_| true);
        assert_eq!(code(page.ask(&PANES).await), Code::Timeout);
        assert!(page.0.lock().unwrap().waiting.is_empty());
    }
}
