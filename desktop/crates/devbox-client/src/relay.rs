//! Moving messages between an open websocket and its caller, in a task of its own.

use bytes::Bytes;
use futures_util::stream::{SplitSink, SplitStream};
use futures_util::{SinkExt, StreamExt};
use tokio::sync::mpsc::{UnboundedReceiver, UnboundedSender, unbounded_channel};
use tokio_tungstenite::tungstenite::Message;

use crate::error::Error;
use crate::gateway::Gateway;
use crate::socket::{self, Socket};

/// How a websocket ended.
pub(crate) enum End {
    /// The gateway closed it.
    Closed { code: Option<u16> },
    /// The connection broke.
    Failed(Error),
}

/// What the caller gets of a websocket.
pub(crate) trait Incoming: Send + Sized + 'static {
    /// `None` for a message that the caller has no use for.
    fn read(message: Bytes) -> Option<Self>;

    /// The last one.
    fn end(end: End) -> Self;
}

/// Hands the socket to a task of its own, so that pings are answered however slow the caller is. Dropping the
/// receiver closes the connection.
pub(crate) fn attach<T: Incoming>(
    gateway: &Gateway,
    socket: Socket,
) -> (UnboundedReceiver<T>, UnboundedSender<Message>) {
    let (messages, to_send) = unbounded_channel();
    let (received, events) = unbounded_channel();
    tokio::spawn(run(gateway.clone(), socket, to_send, received));
    (events, messages)
}

/// Moves messages both ways until the websocket ends or the caller drops it. The two ways don't wait for each
/// other: a program that reads no input must not stop its output.
async fn run<T: Incoming>(
    gateway: Gateway,
    socket: Socket,
    mut to_send: UnboundedReceiver<Message>,
    received: UnboundedSender<T>,
) {
    let (mut sink, mut stream) = socket.split();
    let end = tokio::select! {
        end = receive(&gateway, &mut stream, &received) => Some(end),
        error = transmit(&gateway, &mut sink, &mut to_send) => Some(End::Failed(error)),
        () = received.closed() => None,
    };
    match end {
        Some(end) => {
            to_send.close();
            let _ = received.send(T::end(end));
        }
        None => send_the_rest(&mut sink, &mut to_send).await,
    }
    socket::close(&mut sink).await;
}

/// Passes on what the gateway sends, and gives how that ended.
async fn receive<T: Incoming>(
    gateway: &Gateway,
    stream: &mut SplitStream<Socket>,
    received: &UnboundedSender<T>,
) -> End {
    loop {
        let event = match gateway.next_message(stream).await {
            Ok(Message::Binary(message)) => T::read(message),
            Ok(Message::Close(frame)) => {
                let code = frame.map(|f| f.code.into());
                return End::Closed { code };
            }
            Ok(_) => None,
            Err(error) => return End::Failed(error),
        };
        if let Some(event) = event {
            // Nobody listens any more: `run` sees that by itself.
            let _ = received.send(event);
        }
    }
}

/// Sends what the caller gives, and gives the error that ends it.
async fn transmit(
    gateway: &Gateway,
    sink: &mut SplitSink<Socket, Message>,
    to_send: &mut UnboundedReceiver<Message>,
) -> Error {
    while let Some(message) = to_send.recv().await {
        if let Err(error) = sink.send(message).await {
            return gateway.broken(error);
        }
    }
    // Every sender is gone, and with them the caller.
    std::future::pending().await
}

/// What was given just before the caller let go.
async fn send_the_rest(
    sink: &mut SplitSink<Socket, Message>,
    to_send: &mut UnboundedReceiver<Message>,
) {
    let rest = async {
        while let Ok(message) = to_send.try_recv() {
            sink.send(message).await?;
        }
        Ok::<_, tokio_tungstenite::tungstenite::Error>(())
    };
    let _ = tokio::time::timeout(socket::CLOSE_TIMEOUT, rest).await;
}
