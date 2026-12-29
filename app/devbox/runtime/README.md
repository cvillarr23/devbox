# devbox.runtime

Running sessions:

- `runtime`: the gateway's `Runtime`. It starts, adopts, kills and polls sessions on every target, runs ttyd per session and owns `rt.lock`.
- `terminal_ports`: the loopback ports and base paths of the sessions' ttyd terminals. Gateway only.
- `spawn`: starting a session's zellij and agent, worktrees, folder trust and the terminal environment. Runs on the gateway and, in the helper bundle, on targets.
- `attach`: what `cli.terminal` needs to attach a terminal to a Zellij session, and what `spawn` shares with it. Every terminal that opens pays for its imports, so it takes only `devbox.paths`, `devbox.store.user_config` and small standard-library modules. In the helper bundle.
- `succession`: `devbox succeed`: a session hands over to a fresh successor that takes its children, then ends.
- `target_archive`: the ended remote sessions whose folder on the target is still to be archived, kept until the target has answered. Gateway only.
- `git_info`: the Git widget's reads: cached briefly, one per session at a time; a remote one is a helper command of its own. Gateway only.
- `status_hub`: the dashboard's live session status.
- `provider_models`: a provider's model list (tool-capable models, their context and prices), fetched without a key and cached for ten minutes per provider and remote target. Gateway only.
- `model_choice`: which model `--model auto` starts a session on, picked from that list within the provider's limits. Pure. Gateway only.
- `model_sources`: each model-list source's parser and URL, and the helper's read of a list on a remote target's localhost. Standard library only; in the helper bundle.
- `account_models`: the models a provider's account can use, asked with its key and cached for ten minutes. Gateway only.
- `provider_spend`: what a provider's key has spent of the limit set in Settings, cached for a minute, and what a spawn says about it. Gateway only.
- `spend_sources`: the spend reply's parser, the UTC windows, and the helper's read of the spend for a key whose login is on a remote target. Standard library only; in the helper bundle.
- `spend_watch`: tells running sessions and their PMs, once per period, that their provider's spending limit is reached. Gateway only.
- `watches`: `devbox watch`: checks and stores a session's watches in `devbox.ci.ci_waits`, and ends its watches of descendant sessions from the status hub and the messages they send. Gateway only.
- `attention`: which sessions need the user and why (level, reason, workflow steps, PM roll-ups), judged on the gateway by the status hub. Gateway only.
- `notify`: push notifications.
- `browser`: the shared Chrome and its lock.
- `uploads`: writes a file the user uploads, a chunk at a time, into the session's working directory. Runs on the gateway and, in the helper bundle, on targets.
- `clipboard`: the `clip`/`xclip`/`xsel`/`wl-copy`/`wl-paste` shims (OSC 52). `bin/` runs it with `python3 -m devbox.runtime.clipboard`.

**May import:** `devbox.install`, `devbox.ci`, `devbox.messaging`, `devbox.widgets`, `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)). `runtime` starts ttyd with the `app/terminal.py` launcher (`devbox.cli.terminal`).

**Remote helper bundle:** `spawn`, `attach`, `clipboard` and `uploads` ship to SSH targets (`BUNDLE_APP_FILES` in `devbox/install/bootstrap.py`). Keep their imports bundled.

**Tests:** `tests/unit/runtime/`: `test_account_models.py`, `test_attached_pane.py`, `test_attention.py`, `test_browser_lock.py`, `test_clipboard.py`, `test_git_info.py`, `test_membership.py`, `test_model_choice.py`, `test_notify.py`, `test_provider_models.py`, `test_provider_sessions.py`, `test_provider_spend.py`, `test_spend_watch.py`, `test_runtime.py`, `test_spawn.py`, `test_status_hub.py`, `test_succession.py`, `test_uploads.py`, `test_wait.py`, `test_child_watches.py`, `test_workspace_actions.py`, `test_zellij_reconnect.py`. JS: `tests/web/ui/terminal/browser-clipboard.test.mjs`.

**Docs:** [Configuration: spawning child sessions](../../../docs/guide/pm-workspace.md#spawning-child-sessions), [Runtime profiles](../../../docs/reference/configuration.md#runtime-profiles), [Push notifications](../../../docs/guide/notifications.md#push-notifications), [Host Chrome](../../../docs/install/host-chrome.md), [Design: session runtime](../../../docs/design/session-runtime.md), [Design: attention](../../../docs/design/attention.md).
