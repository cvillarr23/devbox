//! Server-sent events, from bytes as they come off the network.

/// One event as it was sent, before anything knows what it means.
#[derive(Debug, PartialEq)]
pub(crate) struct RawEvent {
    pub(crate) name: String,
    pub(crate) data: String,
}

/// Works on bytes, because a read can end anywhere, also in the middle of a character or of a `\r\n`.
#[derive(Debug, Default)]
pub(crate) struct Parser {
    line: Vec<u8>,
    after_cr: bool,
    name: String,
    data: Vec<String>,
}

impl Parser {
    /// The events that `bytes` completes.
    pub(crate) fn push(&mut self, bytes: &[u8]) -> Vec<RawEvent> {
        let mut events = Vec::new();
        for &byte in bytes {
            let second_half = byte == b'\n' && self.after_cr;
            self.after_cr = byte == b'\r';
            match byte {
                b'\n' if second_half => {}
                b'\n' | b'\r' => events.extend(self.end_line()),
                _ => self.line.push(byte),
            }
        }
        events
    }

    fn end_line(&mut self) -> Option<RawEvent> {
        let line = String::from_utf8_lossy(&self.line).into_owned();
        self.line.clear();
        if line.is_empty() {
            return self.end_event();
        }
        self.read_field(&line);
        None
    }

    /// A line without a name before the colon is a comment, such as the gateway's `: ping`.
    fn read_field(&mut self, line: &str) {
        let (name, value) = line.split_once(':').unwrap_or((line, ""));
        let value = value.strip_prefix(' ').unwrap_or(value);
        match name {
            "event" => value.clone_into(&mut self.name),
            "data" => self.data.push(value.to_owned()),
            _ => {}
        }
    }

    /// An event without data is no event.
    fn end_event(&mut self) -> Option<RawEvent> {
        let name = std::mem::take(&mut self.name);
        let data = std::mem::take(&mut self.data);
        (!data.is_empty()).then(|| RawEvent {
            name,
            data: data.join("\n"),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn event(name: &str, data: &str) -> RawEvent {
        RawEvent {
            name: name.to_owned(),
            data: data.to_owned(),
        }
    }

    #[test]
    fn an_event_can_be_split_anywhere() {
        let sent = "event: patch\r\ndata: {\"title\": \"Größe\"}\r\n\r\n".as_bytes();
        let expected = [event("patch", "{\"title\": \"Größe\"}")];
        for size in 1..=sent.len() {
            let mut parser = Parser::default();
            let events: Vec<RawEvent> = sent.chunks(size).flat_map(|c| parser.push(c)).collect();
            assert_eq!(events, expected, "in pieces of {size}");
        }
    }

    #[test]
    fn comments_and_unknown_fields_are_skipped() {
        let events = Parser::default().push(b": ping\n\nid: 4\nretry: 10\nevent: a\ndata:1\n\n");
        assert_eq!(events, [event("a", "1")]);
    }

    #[test]
    fn data_can_have_several_lines_and_a_name_counts_once() {
        let events =
            Parser::default().push(b"event: a\ndata: 1\ndata: 2\n\ndata: 3\n\nevent: b\n\n");
        assert_eq!(events, [event("a", "1\n2"), event("", "3")]);
    }
}
