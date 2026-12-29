//! Where the access tokens are: the macOS Keychain, or the Secret Service on Linux. Every call can wait for
//! the user, because the system may ask first, so call them on a thread that may block.

use keyring::{Entry, Error};

pub trait Keychain: Send + Sync + 'static {
    /// The token of this gateway, or `None` when there is none.
    fn load(&self, id: &str) -> Result<Option<String>, String>;
    fn save(&self, id: &str, token: &str) -> Result<(), String>;
    /// Removes the token. It is no error when there is none.
    fn delete(&self, id: &str) -> Result<(), String>;
}

/// The keychain of the system. Its items have this service, and the gateway's id as the account.
pub struct SystemKeychain {
    service: &'static str,
}

impl SystemKeychain {
    pub fn new() -> Self {
        let service = "dev.devbox.desktop";
        Self { service }
    }

    fn entry(&self, id: &str) -> Result<Entry, String> {
        Entry::store_status().as_ref().map_err(Error::to_string)?;
        Entry::new(self.service, id).map_err(|e| e.to_string())
    }
}

impl Keychain for SystemKeychain {
    fn load(&self, id: &str) -> Result<Option<String>, String> {
        match self.entry(id)?.get_password() {
            Ok(token) => Ok(Some(token)),
            Err(Error::NoEntry) => Ok(None),
            Err(error) => Err(error.to_string()),
        }
    }

    /// The old item goes first. macOS ties an item to the build that made it, and would ask about the old one
    /// again after every start.
    fn save(&self, id: &str, token: &str) -> Result<(), String> {
        let entry = self.entry(id)?;
        let _ = entry.delete_credential();
        entry.set_password(token).map_err(|e| e.to_string())
    }

    fn delete(&self, id: &str) -> Result<(), String> {
        match self.entry(id)?.delete_credential() {
            Ok(()) | Err(Error::NoEntry) => Ok(()),
            Err(error) => Err(error.to_string()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Needs a keychain that is open. `desktop.yaml` runs it on macOS, by name.
    #[test]
    #[ignore = "writes to the keychain of the system"]
    fn the_system_keychain_keeps_replaces_and_deletes_a_token() {
        let service = "dev.devbox.desktop.test";
        let keychain = SystemKeychain { service };
        let id = uuid::Uuid::new_v4().to_string();
        assert_eq!(keychain.load(&id), Ok(None));
        keychain.save(&id, "first").unwrap();
        keychain.save(&id, "second").unwrap();
        let loaded = keychain.load(&id);
        keychain.delete(&id).unwrap();
        assert_eq!(loaded, Ok(Some("second".to_owned())));
        assert_eq!(keychain.load(&id), Ok(None));
        assert_eq!(keychain.delete(&id), Ok(()));
    }
}
