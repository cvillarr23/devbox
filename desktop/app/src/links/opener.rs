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

    /// `xdg-open` can run for as long as the browser that it starts, so nobody waits for its end.
    #[cfg(not(target_os = "macos"))]
    fn open(&self, url: &Url) -> Result<(), String> {
        match std::env::var_os(super::host_env::IMAGE) {
            Some(image) => from_image::open(url, image.as_ref()),
            None => open::that_detached(url.as_str()).map_err(|error| error.to_string()),
        }
    }
}

/// Opening from inside an AppImage. The `open` crate leaves the environment to its callers there.
#[cfg(not(target_os = "macos"))]
mod from_image {
    use std::env;
    use std::os::unix::process::CommandExt;
    use std::path::Path;
    use std::process::{Child, Command, Stdio};
    use std::thread::{sleep, spawn};
    use std::time::{Duration, Instant};

    use url::Url;

    use crate::links::host_env::{Change, changes};

    /// A launcher that still runs after this has the address and waits for the browser.
    const FAILS_WITHIN: Duration = Duration::from_secs(1);
    const LOOK_EVERY: Duration = Duration::from_millis(20);

    pub fn open(url: &Url, image: &Path) -> Result<(), String> {
        start_first(
            open::commands(url.as_str()),
            &changes(env::vars_os(), image),
        )
    }

    /// Starts the first of COMMANDS that works, or says why the first one didn't.
    fn start_first(commands: Vec<Command>, changes: &[Change]) -> Result<(), String> {
        let mut why = None;
        for mut command in commands {
            prepare(&mut command, changes);
            match hand_over(&mut command) {
                Ok(()) => return Ok(()),
                Err(error) => why.get_or_insert(error),
            };
        }
        Err(why.unwrap_or_else(|| "the system has no program for it".to_owned()))
    }

    /// In a process group of its own, so that what ends the app in a terminal doesn't end the browser.
    fn prepare(command: &mut Command, changes: &[Change]) {
        command.stdin(Stdio::null()).stdout(Stdio::null());
        command.stderr(Stdio::null()).process_group(0);
        for (name, value) in changes {
            match value {
                Some(value) => command.env(name, value),
                None => command.env_remove(name),
            };
        }
    }

    fn hand_over(command: &mut Command) -> Result<(), String> {
        let program = command.get_program().to_string_lossy().into_owned();
        let failed = |why: String| format!("{program}: {why}");
        let mut child = command.spawn().map_err(|error| failed(error.to_string()))?;
        let started = Instant::now();
        while started.elapsed() < FAILS_WITHIN {
            match child
                .try_wait()
                .map_err(|error| failed(error.to_string()))?
            {
                Some(status) if status.success() => return Ok(()),
                Some(status) => return Err(failed(status.to_string())),
                None => sleep(LOOK_EVERY),
            }
        }
        collect(child);
        Ok(())
    }

    /// Without this an ended launcher stays in the process table until the app quits.
    fn collect(mut child: Child) {
        spawn(move || child.wait());
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        fn shell(script: &str) -> Command {
            let mut command = Command::new("/bin/sh");
            command.args(["-c", script]);
            command
        }

        #[test]
        fn the_program_gets_the_changed_environment() {
            let mut command = shell(r#"test "$KEPT" = host && test -z "${GONE+set}""#);
            command.env("KEPT", "image").env("GONE", "image");
            let changes = [("KEPT".into(), Some("host".into())), ("GONE".into(), None)];
            assert_eq!(start_first(vec![command], &changes), Ok(()));
        }

        #[test]
        fn the_next_program_is_tried_when_one_is_missing_or_fails() {
            let missing = || Command::new("/nonexistent/opener");
            let works = vec![missing(), shell("exit 3"), shell("exit 0")];
            assert_eq!(start_first(works, &[]), Ok(()));
            let why = start_first(vec![shell("exit 3"), missing()], &[]).unwrap_err();
            assert!(why.contains("/bin/sh") && why.contains('3'), "{why}");
        }

        #[test]
        fn nobody_waits_for_a_program_that_goes_on() {
            let started = Instant::now();
            assert_eq!(start_first(vec![shell("sleep 5")], &[]), Ok(()));
            assert!(started.elapsed() < Duration::from_secs(4));
        }
    }
}
