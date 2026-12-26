//! Does an updated Mac app keep its keychain item and its permission to notify? Asked of an app signed ad hoc, with
//! a self-made certificate, and with the free Apple Development certificate if this Mac has one. Each is replaced by
//! its next version in place.
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const APP: &str = "Kit Update.app";

/// The two signed versions, and the one place they're installed to in turn.
struct Update {
    versions: PathBuf,
    installed: PathBuf,
}

/// No questions asked: with prompts turned off, a read that would prompt fails.
pub fn keychain(home: &Path) -> Value {
    let mut results = Map::new();
    if let Err(reason) = sign_with_apple_certificate(home) {
        results.insert("apple".into(), format!("not measured: {reason}").into());
    }
    for signing in ["adhoc", "cert", "apple"].into_iter().filter(|s| home.join("update").join(s).exists()) {
        let update = Update::new(home, signing);
        results.insert(signing.into(), update.keychain().unwrap_or_else(|error| json!({"error": error})));
        update.uninstall();
    }
    results.into()
}

/// Signs copies of the two versions with the first Apple Development certificate. macOS may ask to use its key.
fn sign_with_apple_certificate(home: &Path) -> Result<(), String> {
    let identity = apple_identity().ok_or("this Mac has no Apple Development certificate")?;
    let (from, to) = (home.join("update/adhoc"), home.join("update/apple"));
    let _ = std::fs::remove_dir_all(&to);
    let done = |command: &mut Command| command.stderr(Stdio::null()).status().is_ok_and(|s| s.success());
    let signed = done(Command::new("ditto").arg(&from).arg(&to))
        && ["1", "2"].iter().all(|version| {
            done(Command::new("codesign").args(["--force", "--identifier", "dev.devbox.kit.update", "--sign", &identity]).arg(to.join(version).join(APP)))
        });
    if !signed {
        let _ = std::fs::remove_dir_all(&to);
        return Err("signing with the Apple Development certificate failed".into());
    }
    Ok(())
}

fn apple_identity() -> Option<String> {
    let output = Command::new("security").args(["find-identity", "-v", "-p", "codesigning"]).output().ok()?;
    let listed = String::from_utf8_lossy(&output.stdout).into_owned();
    listed.lines().find(|l| l.contains("\"Apple Development"))?.split_whitespace().nth(1).map(String::from)
}

/// Sends a notification from version 1 and then from version 2. ASK puts a question to the user.
pub fn notifications(home: &Path, ask: impl Fn(&str) -> Result<String, String>) -> Result<Value, String> {
    let signing = if home.join("update/apple").exists() { "apple" } else { "cert" };
    let update = Update::new(home, signing);
    println!("\nA small app called Kit Update asks to send notifications. Please allow it.");
    let mut results = Map::from_iter([("signing".to_string(), signing.into())]);
    for version in ["1", "2"] {
        update.install(version)?;
        let outcome = update.notify()?;
        println!("  version {version}: {outcome}");
        results.insert(format!("version_{version}"), outcome.into());
    }
    results.insert("both_seen".into(), ask("Did a notification from version 1 and one from version 2 both appear?")?.into());
    results.insert("asked_again".into(), ask("Did macOS ask you for permission a second time, for version 2?")?.into());
    update.uninstall();
    Ok(results.into())
}

impl Update {
    fn new(home: &Path, signing: &str) -> Self {
        Self { versions: home.join("update").join(signing), installed: home.join(APP) }
    }

    fn install(&self, version: &str) -> Result<(), String> {
        self.uninstall();
        let copied = Command::new("ditto").arg(self.versions.join(version).join(APP)).arg(&self.installed).status();
        copied.is_ok_and(|s| s.success()).then_some(()).ok_or("can't install the update app".into())
    }

    fn uninstall(&self) {
        let _ = std::fs::remove_dir_all(&self.installed);
    }

    fn keychain(&self) -> Result<Value, String> {
        self.install("1")?;
        let (stored, read_by_same) = (self.run("store")?, self.run("read")?);
        self.install("2")?;
        let read_by_update = self.run("read")?;
        self.install("1")?;
        let removed = self.run("remove")?;
        Ok(json!({"stored": stored, "read_by_same_version": read_by_same, "read_by_update": read_by_update, "removed": removed}))
    }

    fn run(&self, action: &str) -> Result<String, String> {
        let mut app = Command::new(self.installed.join("Contents/MacOS/kit-update"));
        let mut child = app.arg(action).stdout(Stdio::piped()).spawn().map_err(|e| format!("can't start the update app: {e}"))?;
        let limit = Instant::now() + Duration::from_secs(20);
        while child.try_wait().map_err(|e| e.to_string())?.is_none() {
            if Instant::now() > limit {
                let _ = child.kill();
                return Ok("no answer in 20 seconds".into());
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let output = child.wait_with_output().map_err(|e| e.to_string())?;
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
    }

    /// Started the way Finder does it: a program run from a terminal would ask in the terminal's name.
    fn notify(&self) -> Result<String, String> {
        let outcome = std::env::temp_dir().join(format!("kit-notify-{}", std::process::id()));
        let _ = std::fs::remove_file(&outcome);
        let opened = Command::new("open").arg("-W").arg("-n").arg(&self.installed).arg("--args").arg("notify").arg(&outcome).status();
        opened.map_err(|e| e.to_string())?;
        let text = std::fs::read_to_string(&outcome).unwrap_or_else(|_| "no answer".into());
        let _ = std::fs::remove_file(&outcome);
        Ok(text)
    }
}
