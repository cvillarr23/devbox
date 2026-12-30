//! `/browser/websockify`: the screen, keyboard and mouse of the gateway's own Chrome, as a VNC stream.
//! This crate only carries the bytes: the program that draws the screen speaks the protocol.

use bytes::Bytes;
use tokio::sync::mpsc::{UnboundedReceiver, UnboundedSender};
use tokio_tungstenite::tungstenite::Message;

use crate::error::Error;
use crate::gateway::Gateway;
use crate::relay::{self, End, Incoming};
use crate::socket::MAX_MESSAGE;

/// An open screen. It never connects again by itself. Dropping it closes the connection and leaves the browser
/// running.
#[derive(Debug)]
pub struct Screen {
    received: UnboundedReceiver<Result<Bytes, Error>>,
    sender: ScreenSender,
}

impl Screen {
    /// The next bytes. An error is why the screen ended, and `None` comes after it.
    ///
    /// Bytes wait here without a limit. There are few of them: a VNC server sends a picture only when the
    /// viewer asks for the next one.
    pub async fn next(&mut self) -> Option<Result<Bytes, Error>> {
        self.received.recv().await
    }

    /// A handle to send with, which can be cloned and used while another task waits in [`Self::next`].
    pub fn sender(&self) -> ScreenSender {
        self.sender.clone()
    }
}

/// Sends to a [`Screen`], in order and without waiting.
#[derive(Clone, Debug)]
pub struct ScreenSender {
    messages: UnboundedSender<Message>,
}

impl ScreenSender {
    /// [`Error::Closed`] once the screen has ended.
    pub fn send(&self, bytes: Vec<u8>) -> Result<(), Error> {
        if bytes.len() > MAX_MESSAGE {
            return Err(Error::invalid("more bytes than one message can hold"));
        }
        let sent = self.messages.send(Message::binary(bytes));
        sent.map_err(|_| Error::Closed)
    }
}

impl Incoming for Result<Bytes, Error> {
    fn read(message: Bytes) -> Option<Self> {
        Some(Ok(message))
    }

    fn end(end: End) -> Self {
        Err(match end {
            End::Closed { .. } => Error::network("the gateway closed the connection"),
            End::Failed(error) => error,
        })
    }
}

impl Gateway {
    /// Opens the screen of the gateway's browser. [`Error::Unavailable`] means that the browser isn't running;
    /// see [`Gateway::start_browser`].
    pub async fn screen(&self) -> Result<Screen, Error> {
        self.require("browser").await?;
        let url = self.url(&["browser", "websockify"])?;
        let socket = self.open_socket(url, None).await?;
        let (received, messages) = relay::attach(self, socket);
        let sender = ScreenSender { messages };
        Ok(Screen { received, sender })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testing::{Accepted, SocketServer, TOKEN, serve};

    async fn open(server: &SocketServer) -> (Screen, Accepted) {
        let (screen, accepted) = tokio::join!(server.gateway.screen(), server.accept());
        (screen.unwrap(), accepted)
    }

    #[tokio::test]
    async fn bytes_go_both_ways_as_they_are() {
        let server = SocketServer::start("browser").await;
        let (mut screen, mut peer) = open(&server).await;
        assert_eq!(peer.path, "/browser/websockify");
        assert_eq!(peer.header("authorization"), format!("Bearer {TOKEN}"));
        assert_eq!(peer.header("origin"), server.origin());

        peer.send(Message::binary(b"RFB 003.008\n".to_vec())).await;
        let greeting = Bytes::from_static(b"RFB 003.008\n");
        assert_eq!(screen.next().await, Some(Ok(greeting)));
        screen.sender().send(vec![0, 1, 255]).unwrap();
        assert_eq!(peer.read().await, [0, 1, 255]);
    }

    #[tokio::test]
    async fn an_end_at_the_gateway_is_told_once() {
        let server = SocketServer::start("browser").await;
        let (mut screen, mut peer) = open(&server).await;
        peer.close(1000).await;
        let end = screen.next().await;
        assert!(matches!(end, Some(Err(Error::Network { .. }))), "{end:?}");
        assert_eq!(screen.next().await, None);
        assert_eq!(screen.sender().send(vec![1]), Err(Error::Closed));
    }

    #[tokio::test]
    async fn dropping_it_closes_the_connection() {
        let server = SocketServer::start("browser").await;
        let (screen, mut peer) = open(&server).await;
        drop(screen);
        assert!(matches!(peer.next().await, Message::Close(_)));
    }

    #[tokio::test]
    async fn a_gateway_without_a_browser_is_not_asked_for_its_screen() {
        let server = serve(vec![(200, r#"{"features": ["answer"]}"#.to_owned())]).await;
        let feature = "browser".to_owned();
        let opened = server.gateway.screen().await.err();
        assert_eq!(opened, Some(Error::MissingFeature { feature }));
        assert_eq!(server.requests().await.len(), 1);
    }
}
