//! What opens a web address in the user's browser. Only this file starts a program.

use url::Url;

/// Opens an address that [`super::check`] let through. It may block.
pub trait Opener: Send + Sync {
    fn open(&self, url: &Url) -> Result<(), String>;
}

pub struct SystemOpener;

impl Opener for SystemOpener {
    /// macOS's `open` ends at once and says whether it worked.
    #[cfg(target_os = "macos")]
    fn open(&self, url: &Url) -> Result<(), String> {
        open::that(url.as_str()).map_err(|error| error.to_string())
    }

    /// `xdg-open` can run for as long as the browser that it starts, so nobody waits for it.
    #[cfg(not(target_os = "macos"))]
    fn open(&self, url: &Url) -> Result<(), String> {
        open::that_detached(url.as_str()).map_err(|error| error.to_string())
    }
}
