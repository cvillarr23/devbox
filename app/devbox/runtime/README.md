# devbox.runtime

Running sessions:

- `runtime`: the gateway's `Runtime`. It starts, adopts, kills and polls sessions on every target, runs ttyd per session and owns `rt.lock`.
- `spawn`: starting a session's zellij and agent, worktrees, folder trust and the terminal environment. Runs on the gateway and, in the helper bundle, on targets.
- `status_hub`: the dashboard's live session status.
- `notify`: push notifications.
- `browser`: the shared Chrome and its lock.
- `clipboard`: the `clip`/`xclip`/`xsel`/`wl-copy`/`wl-paste` shims (OSC 52). `bin/` runs it with `python3 -m devbox.runtime.clipboard`.

**May import:** `devbox.install`, `devbox.messaging`, `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)). `runtime` still starts `app/terminal.py` for ttyd until `terminal` moves to `devbox.cli`.

**Remote helper bundle:** `spawn` ships to SSH targets (`BUNDLE_APP_FILES` in `devbox/install/bootstrap.py`). Keep its imports bundled.

**Tests:** `tests/test_runtime.py`, and `app/tests/test_spawn.py`, `test_status_hub.py`, `test_notify.py`, `test_browser_lock.py`, `test_clipboard.py`, `test_attached_pane.py`, `test_wait.py`, `test_workspace_actions.py`, `test_zellij_reconnect.py`, `browser-clipboard.test.cjs`. They move to `tests/unit/runtime/` and `tests/web/` with the test moves.

**Docs:** [Configuration: spawning child sessions](../../../docs/configuration.md#spawning-child-sessions), [Runtime profiles](../../../docs/configuration.md#runtime-profiles), [Push notifications](../../../docs/configuration.md#push-notifications), [Host Chrome](../../../docs/host-chrome.md), [Design: session runtime](../../../docs/design/session-runtime.md).
