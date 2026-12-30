//! Which URLs the app hands to the system. The gateway has the same rules, and the app doesn't rely on them:
//! the system would run whatever program belongs to another scheme.

use url::Url;

/// The longest URL the gateway takes.
const LONGEST: usize = 8192;

/// The URL to open, or `None` for one that the app never opens. What was checked is what gets opened, so the
/// caller must open the answer and not the text.
pub fn web_url(text: &str) -> Option<Url> {
    if text.chars().count() > LONGEST || text.chars().any(char::is_control) {
        return None;
    }
    let url = Url::parse(text).ok()?;
    is_plain_web(&url).then_some(url)
}

fn is_plain_web(url: &Url) -> bool {
    let is_web = matches!(url.scheme(), "http" | "https") && url.has_host();
    is_web && url.username().is_empty() && url.password().is_none()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_web_address_is_opened_as_it_was_checked() {
        let opened = |text| web_url(text).map(String::from);
        assert_eq!(
            opened("https://example.com/a?b=c#d").as_deref(),
            Some("https://example.com/a?b=c#d")
        );
        assert_eq!(
            opened("HTTP://Example.com:8080").as_deref(),
            Some("http://example.com:8080/")
        );
    }

    #[test]
    fn nothing_but_a_plain_web_address_is_opened() {
        let long = format!("https://example.com/{}", "a".repeat(LONGEST));
        let refused = [
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            "java\nscript:alert(1)",
            "data:text/html,hello",
            "file:///etc/passwd",
            "ssh://example.com",
            "//example.com",
            "example.com",
            "https://",
            "https://user@example.com",
            "https://:secret@example.com",
            "https://example.com/\u{0}",
            "https://exa\tmple.com",
            "-a Calculator",
            "",
            long.as_str(),
        ];
        for text in refused {
            assert_eq!(web_url(text), None, "{text:?}");
        }
    }
}
