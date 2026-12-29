//! Proof that the built app can't reach a remote address, for CI. Only debug builds hold this code, and
//! it runs only when `DEVBOX_DESKTOP_CSP_CHECK` is set: the page tries a remote `fetch` and a remote
//! `<script>`, and the app exits 0 only when its content security policy refused both.

use std::{env, process, thread, time::Duration};

use serde::Deserialize;
use tauri::{Builder, Runtime, webview::PageLoadEvent};

const VARIABLE: &str = "DEVBOX_DESKTOP_CSP_CHECK";
const TIME_LIMIT: Duration = Duration::from_secs(60);

// A refusal counts only with its `securitypolicyviolation` event: a runner with no network would make
// both requests fail with any policy, or none.
const PROBE: &str = r#"
(async () => {
  const refused = new Set();
  document.addEventListener('securitypolicyviolation', (e) => refused.add(e.effectiveDirective));
  const fetchFailed = await fetch('https://example.com').then(() => false, () => true);
  const scriptFailed = await new Promise((done) => {
    const script = document.createElement('script');
    script.onload = () => done(false);
    script.onerror = () => done(true);
    script.src = 'https://example.com/probe.js';
    document.head.append(script);
  });
  await new Promise((done) => setTimeout(done, 500));
  await window.__TAURI__.core.invoke('csp_check_report', {
    report: {
      fetchRefused: fetchFailed && refused.has('connect-src'),
      scriptRefused: scriptFailed && refused.has('script-src-elem'),
      rendered: document.querySelector('.app-window .dx-splitter') !== null,
    },
  });
})();
"#;

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Report {
    fetch_refused: bool,
    script_refused: bool,
    /// The window's components drew, so the import map and the module graph work under the policy.
    rendered: bool,
}

impl Report {
    fn passed(&self) -> bool {
        self.fetch_refused && self.script_refused && self.rendered
    }
}

/// Whether this run is the check.
pub fn is_on() -> bool {
    env::var_os(VARIABLE).is_some()
}

/// The report's command is in the list in `main.rs`, because a Tauri app has only one such list.
pub fn install<R: Runtime>(builder: Builder<R>) -> Builder<R> {
    if !is_on() {
        return builder;
    }
    fail_after(TIME_LIMIT);
    builder.on_page_load(|webview, payload| {
        if payload.event() == PageLoadEvent::Finished {
            webview.eval(PROBE).expect("the probe could not be sent");
        }
    })
}

/// A page that never reports must fail the check, not hang it.
fn fail_after(limit: Duration) {
    thread::spawn(move || {
        thread::sleep(limit);
        eprintln!("CSP check: no report after {limit:?}");
        process::exit(2);
    });
}

#[tauri::command]
pub fn csp_check_report(report: Report) {
    println!("CSP check: {report:?}");
    process::exit(i32::from(!report.passed()));
}

#[cfg(test)]
mod tests {
    use super::Report;

    fn report(fetch_refused: bool, script_refused: bool, rendered: bool) -> Report {
        Report {
            fetch_refused,
            script_refused,
            rendered,
        }
    }

    #[test]
    fn passes_only_when_both_are_refused_and_the_window_drew() {
        assert!(report(true, true, true).passed());
        assert!(!report(false, true, true).passed());
        assert!(!report(true, false, true).passed());
        assert!(!report(true, true, false).passed());
    }
}
