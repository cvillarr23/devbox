# Security policy

## Reporting a vulnerability

Report it privately through GitHub: on this repository's **Security** tab, choose **Report a vulnerability** ([direct link](https://github.com/cvillarr23/devbox/security/advisories/new)). Please don't open a public issue or pull request for a vulnerability.

Include what you found, how to reproduce it, the devbox version (`devbox update --check` prints it), and how devbox was installed (Docker, Kubernetes or native). Leave out real tokens, transcripts and other secrets; describe them instead.

You'll get a reply within a week. A fix ships as a normal release, and the advisory is published once the release is out, with credit if you want it.

## Supported versions

Only the latest release is supported. Every merged change ships as a release at once, so a fix lands in the next release rather than as a backport. Update with `devbox update`, or see [Updates](docs/guide/updates.md).

## Scope

In scope:

- The gateway: its HTTP and WebSocket API, the dashboard, access auth and the control socket.
- Session isolation between a gateway, its sessions, and SSH or Kubernetes environments.
- The CLI, the MCP server, the hooks and the remote helper.
- Secrets handling: OpenBao or Vault, GitHub logins and elevated access.
- Telemetry, below.

Out of scope: an agent that is already running in a session doing what its user could do. Sessions run as the gateway's user, so the agent can read that user's files. Problems in Claude Code, Codex, ttyd or other upstream tools belong with those projects. Tell us if devbox makes one worse.

## Telemetry

Telemetry is being built (epic #292). Until a release ships it, devbox sends nothing, and the commands below don't exist yet. Once it ships, it is off until the user pairs an install with a collector they run. Sending goes only to that collector. Nothing is sent to the devbox project. The design is in [docs/design/telemetry.md](docs/design/telemetry.md) and the threat model in [docs/design/telemetry-threat-model.md](docs/design/telemetry-threat-model.md). Every event and field that may be sent is listed in [docs/guide/telemetry.md](docs/guide/telemetry.md).

Report these as vulnerabilities:

- A push containing anything outside the catalog: a free string, a name, a path, a URL, a host, a token or text from a session.
- Sending without a pairing, or while `DO_NOT_TRACK=1`, `DEVBOX_TELEMETRY=0` or `[telemetry] locked` says off.
- A push token that works on any route other than `POST /api/stats/push`, or that can write another install's rows.
- A push token or export token that appears in logs, `devbox doctor`, bug reports or a session's env.
- A sender that bypasses the configured proxy, follows a redirect, or sends over plain HTTP.

If you find that telemetry sent something it shouldn't have:

1. Unpair the sender: Settings → Telemetry → Unpair, or `devbox telemetry unpair`.
2. On the collector, revoke that install and delete its rows: `devbox stats revoke <install>`, then `devbox stats forget <install>`.
3. Report it as above, with the row or field involved. `devbox telemetry show` prints what would be sent next.

The fix ships in a release that blocks the bad field in the catalog. If the bad field was in a released schema, the release also raises the schema, and the collector's `min_schema` then stops older senders.
