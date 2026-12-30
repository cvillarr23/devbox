# Updates

## Updates

The gateway asks GitHub for the latest devbox release (`GET https://api.github.com/repos/cvillarr23/devbox/releases/latest`, or the newest releases on the `pre-release` channel) once per `updates.check_every` (default `6h`, at least `15m`). It sends the previous answer's ETag, so an unchanged release costs nothing against the rate limit. It sends nothing about the install and makes no other calls. The request goes through `HTTPS_PROXY` and the CA bundle from `DEVBOX_CA_CERTS` like the rest of devbox. Releases of the desktop app (`desktop-v*` tags) are in the same repository and are never offered. Drafts are never offered, and pre-releases only on the `pre-release` channel. The last answer is kept in `<state>/updates.json`.

`updates.mode` is `notify` by default: the dashboard shows "devbox vX.Y.Z is available" with the release notes, `devbox doctor` reports it under `update`, and `GET /api/updates` returns `{current, latest, available, kind, mode, channel, checked_at, error, instructions, helpers}`. What it offers depends on the install (`kind`):

| Install | Offers |
|---|---|
| Native macOS (`native`) | Update now, which runs the installer for the new release ([macOS: Upgrade](../install/macos-native.md#upgrade)); `auto` mode installs it by itself |
| Docker Compose (`docker`) | The commands to pull the new release; the container never replaces its own image |
| Kubernetes (`kubernetes`) | Nothing to run: Argo CD and its Image Updater manage the release |

On a native install, **Update now** (`POST /api/updates/apply`, a dashboard-only user action) and `devbox update` install the release, and `auto` mode installs it by itself at a safe moment inside `updates.window`; see [macOS: Updating from devbox](../install/macos-native.md#updating-from-devbox). The apply route answers `409 {"error": "busy", "reason"}` while an agent is working or waiting, someone is typing or a session is starting, unless the body has `"force": true`, and `409 {"error": "unverified"}` for a release without signed checksums unless it has `"unverified": true`. `GET /api/updates` also reports `safe` (`{ok, reason}`), `running` and `last_result`, the outcome of the last update. `updates.notify_pms` sends that outcome as an `update` message to each top-level PM session.

`devbox update [--check] [--yes] [--force] [--allow-unverified]` asks for a fresh check, prints what is available and, on a native install, runs the installer after asking (`--yes` skips the question). On Docker and Kubernetes it prints the instructions.

`helpers` lists the release each connected SSH or remote helper reported. With `auto_bootstrap` they follow the gateway's release on their own (see [Hooks and bootstrap](../reference/configuration.md#hooks-and-bootstrap)). `off` stops the checks.

