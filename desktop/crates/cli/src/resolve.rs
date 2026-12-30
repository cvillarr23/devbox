//! From what the user types to the ids the app takes.

use crate::protocol::{Code, Failure, Gateway, Session};

/// The id of the gateway with this id or this name.
pub fn gateway(gateways: &[Gateway], typed: &str) -> Result<String, Failure> {
    if gateways.iter().any(|gateway| gateway.id == typed) {
        return Ok(typed.to_owned());
    }
    let named = gateways.iter().filter(|gateway| gateway.label == typed);
    let ids: Vec<&str> = named.map(|gateway| gateway.id.as_str()).collect();
    one(&ids, &format!("gateway {typed:?}")).map(str::to_owned)
}

/// The uid of the session with this uid or this name.
pub fn session(sessions: &[Session], typed: &str) -> Result<String, Failure> {
    if sessions.iter().any(|session| session.uid == typed) {
        return Ok(typed.to_owned());
    }
    let named = sessions.iter().filter(|session| session.name == typed);
    let uids: Vec<&str> = named.map(|session| session.uid.as_str()).collect();
    one(&uids, &format!("session {typed:?}")).map(str::to_owned)
}

/// Never guesses between several.
fn one<'a>(ids: &[&'a str], what: &str) -> Result<&'a str, Failure> {
    match ids {
        [id] => Ok(id),
        [] => Err(Failure::new(Code::NotFound, format!("no {what}"))),
        _ => {
            let message = format!("more than one {what}: use an id ({})", ids.join(", "));
            Err(Failure::new(Code::BadRequest, message))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn named(id: &str, label: &str) -> Gateway {
        Gateway {
            id: id.to_owned(),
            label: label.to_owned(),
            status: "connected".to_owned(),
            version: None,
        }
    }

    #[test]
    fn a_session_is_found_by_its_name_or_uid() {
        let named = |name: &str, uid: &str| Session {
            gateway: "g1".to_owned(),
            uid: uid.to_owned(),
            name: name.to_owned(),
            title: String::new(),
            state: String::new(),
            level: None,
            reason: None,
            branch: String::new(),
            prs: Vec::new(),
            prompts: Vec::new(),
            stale: false,
        };
        let all = [named("billing", "u1"), named("api", "u2")];
        assert_eq!(session(&all, "billing").unwrap(), "u1");
        assert_eq!(session(&all, "u2").unwrap(), "u2");
        assert_eq!(session(&all, "bill").unwrap_err().code, Code::NotFound);
    }

    #[test]
    fn a_gateway_is_found_by_its_name_or_id_and_never_guessed() {
        let all = [
            named("g1", "home"),
            named("g2", "work"),
            named("g3", "work"),
        ];
        assert_eq!(gateway(&all, "home").unwrap(), "g1");
        assert_eq!(gateway(&all, "g3").unwrap(), "g3");
        assert_eq!(gateway(&all, "away").unwrap_err().code, Code::NotFound);
        let several = gateway(&all, "work").unwrap_err();
        assert_eq!(several.code, Code::BadRequest);
        assert!(several.message.contains("g2, g3"), "{}", several.message);
    }
}
