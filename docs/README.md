# devbox docs

Start with the [README](../README.md) for what devbox is and the quickstarts.

## [Install](install/README.md)

- [Native macOS install](install/macos-native.md): the gateway and sessions on a Mac, without Docker.
- [Mac target](install/mac-target.md): a Mac as an SSH environment for native sessions.
- [Work machine](install/work-machine.md): a work laptop with a corporate proxy, CA bundle and dotfiles.
- [Host Chrome](install/host-chrome.md): agents driving the host's Chrome, and devbox's own remote Chrome.
- [Cloudflare Access](install/cloudflare-access.md): the gateway behind Cloudflare Access, with service tokens limited to the telemetry routes.

## [Guide](guide/README.md)

- [Session widgets](guide/session-widgets.md): notes, needs, todo, git, ports, files, journal and the widget store.
- [Messaging](guide/messaging.md): messages between sessions and their urgency.
- [Work items, PRs, CI waits and watches](guide/work-items.md): GitHub and Jira items, a session's PRs, `devbox wait-ci`, `devbox watch`.
- [PM workspace](guide/pm-workspace.md): the PM digest, spawning child sessions, the workspace.
- [Secrets and logins](guide/secrets.md): OpenBao or Vault, OIDC logins, elevated access, privileged SSH.
- [Updates](guide/updates.md): checking for and applying releases.
- [Dotfiles](guide/dotfiles.md): whether this machine's dotfiles are up to date, and syncing them.
- [Push notifications](guide/notifications.md): ntfy.
- [Session usage](guide/usage.md): token usage and the cost estimate, and `devbox stats` for usage, cost and reliability over days.
- [Cheap restarts](guide/cheap-restarts.md): hand-off, then `/clear`.
- [Telemetry](guide/telemetry.md): what a paired install would send, what is never sent, and how to turn it off; the event catalog.

## [Reference](reference/README.md)

- [Configuration](reference/configuration.md): environment variables, settings, mounts, bootstrap, network, agents.
- [HTTP API](api.md): the gateway's routes, authentication, event streams and terminal websocket, for native clients.
- [Model providers](reference/providers.md): `[providers.<id>]`, key references (`bao:`, `env:`, `none`), the personal OpenBao or Vault path and the provider API.
- [Agent hooks](reference/hooks.md): every Claude Code and Codex hook event, the managed Pi extension, which ones devbox registers, their payloads and what devbox keeps.

## [Operations](operations/README.md)

- [Operations](operations/README.md): storage, backup and restore, upgrades, the two-pod deployment, releasing and the release gate.
- [Validation](operations/validation.md): the smoke and acceptance checks, and the manual checklists.
- [Comms cost](operations/comms-cost.md): how much usage goes to devbox comms, `scripts/comms_cost.py` and the baseline.

## Design

- [Architecture](design/architecture.md): the processes, the Python packages and how they depend on each other.
- [Layout](design/layout.md): the repository layout and why paths are where they are.
- [Session runtime](design/session-runtime.md): the separate workers pod.
- [PM workspace](design/pm-workspace.md): the PM workspace's design.
- [Attention](design/attention.md): which sessions need you and why: levels, reasons, workflows and their steps.
- [Dashboard UI](design/ui.md): the design system, components and tokens.
- [Desktop app](design/desktop-app.md): the toolkit and terminal renderer for Devbox Desktop, the measurements behind the choice, and the rules its tickets follow. Its code is in `desktop/`; [build and run](../desktop/README.md), [control it from scripts](../desktop/docs/control.md).
- [Telemetry](design/telemetry.md): the private push of daily usage rollups between gateways, and the parked public pipeline.
- [Telemetry threat model](design/telemetry-threat-model.md): STRIDE for the private push, its accepted risks, and the parked public pipeline's threats.
