//! The address of a gateway, as the user types or pastes it.

use url::{Host, Url};

use super::problem::Problem;

/// The origin of what was typed. A path is dropped, because people paste the address of a page.
pub fn parse(typed: &str) -> Result<Url, Problem> {
    let mut url = with_scheme(typed.trim()).map_err(|e| Problem::Invalid {
        reason: e.to_string(),
    })?;
    url.set_path("/");
    url.set_query(None);
    url.set_fragment(None);
    Ok(url)
}

/// Without a scheme it is `https`, or `http` for a gateway on this machine.
fn with_scheme(typed: &str) -> Result<Url, url::ParseError> {
    if typed.contains("://") {
        return Url::parse(typed);
    }
    let http = Url::parse(&format!("http://{typed}"))?;
    if is_this_machine(&http) {
        return Ok(http);
    }
    Url::parse(&format!("https://{typed}"))
}

fn is_this_machine(url: &Url) -> bool {
    match url.host() {
        Some(Host::Domain(name)) => name == "localhost" || name.ends_with(".localhost"),
        Some(Host::Ipv4(ip)) => ip.is_loopback(),
        Some(Host::Ipv6(ip)) => ip.is_loopback(),
        None => false,
    }
}

/// Whether a token sent there crosses the network unencrypted.
pub fn is_insecure(url: &Url) -> bool {
    url.scheme() == "http" && !is_this_machine(url)
}

/// The host, with its port when that is not the scheme's own: the label when the user gives none.
pub fn short_name(url: &Url) -> String {
    let host = url.host_str().unwrap_or_default();
    match url.port() {
        Some(port) => format!("{host}:{port}"),
        None => host.to_owned(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_typed_address_becomes_an_origin() {
        for (typed, origin) in [
            (" devbox.example.com ", "https://devbox.example.com/"),
            (
                "devbox.example.com:7680",
                "https://devbox.example.com:7680/",
            ),
            ("localhost:7680", "http://localhost:7680/"),
            ("127.0.0.1:7680/login", "http://127.0.0.1:7680/"),
            ("http://10.0.0.5:7680/a?b=c#d", "http://10.0.0.5:7680/"),
        ] {
            assert_eq!(parse(typed).unwrap().as_str(), origin);
        }
        for wrong in ["", "https://", "a b"] {
            assert!(matches!(parse(wrong), Err(Problem::Invalid { .. })));
        }
    }

    #[test]
    fn only_http_to_another_machine_is_insecure() {
        let insecure = |typed| is_insecure(&parse(typed).unwrap());
        assert!(insecure("http://10.0.0.5:7680"));
        assert!(insecure("http://devbox.example.com"));
        assert!(!insecure("https://devbox.example.com"));
        assert!(!insecure("http://localhost:7680"));
        assert!(!insecure("http://[::1]:7680"));
    }

    #[test]
    fn the_short_name_has_a_port_only_when_it_matters() {
        let name = |typed| short_name(&parse(typed).unwrap());
        assert_eq!(name("https://devbox.example.com"), "devbox.example.com");
        assert_eq!(name("localhost:7680"), "localhost:7680");
    }
}
