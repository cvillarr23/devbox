# Configuration reference

Environment variables and settings, mounts, bootstrap, and the network and agent knobs. How to use the features these configure is in the [guide](../guide/).

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEVBOX_PORT` | `7680` | Container HTTP port |
| `DEVBOX_BIND_HOST` | `0.0.0.0` | Address the HTTP listeners bind. The native macOS install sets `127.0.0.1` ([native macOS](../install/macos-native.md)) |
| `DEVBOX_STATE_DIR` | `/data` | Notes, runtime registry, and generated access token |
| `DEVBOX_STUCK_AFTER` | `600` | Seconds a session's agent, or a command it started, must stay in an uninterruptible kernel wait (`D` on Linux, `U` on macOS, for example `ls` on a dead network mount) before the session is flagged `stuck`. The session stays `working`; nothing is signalled or killed |
| `DEVBOX_WORKSPACE` | `/workspace` | Setting `general.workspace`. Session starting directory. A remote session with no directory starts in the target's `DEVBOX_WORKSPACE` when set, otherwise its home directory; restoring a remote session whose directory was removed starts in the nearest existing parent |
| `DEVBOX_ENVIRONMENTS` | `/etc/devbox/environments.yaml` | Named target configuration. Environments added on the Settings page go to `environments.local.yaml` in `DEVBOX_STATE_DIR` and replace entries of the same name |
| `DEVBOX_OPEN_TARGET` | `auto` (`local` on the native macOS install) | Setting `general.open_target`. Destination used by `BROWSER` and `xdg-open`: `auto` opens localhost and cluster-internal URLs (`*.svc`, `*.cluster.local`, `*.internal`) in devbox's Chrome and everything else in the viewer's browser; `local` or `remote` forces one |
| `DEVBOX_AUTH_MODE` | `token` | `token` login, `proxy` for externally authenticated access, or `cloudflare-access` to verify the Cloudflare Access JWT |
| `DEVBOX_ACCESS_TEAM_DOMAIN` | unset | `cloudflare-access` only, required: team domain, e.g. `myteam.cloudflareaccess.com` |
| `DEVBOX_ACCESS_AUD` | unset | `cloudflare-access` only, required: Access application AUD tag; comma-separated to accept several applications. A telemetry collector needs one for each stats route ([Cloudflare Access](../install/cloudflare-access.md)) |
| `DEVBOX_ACCESS_EMAILS` | unset | `cloudflare-access` only, optional: comma-separated allowlist matched case-insensitively against the JWT `email` claim. A JWT with no email (an Access service token) is refused on every route but `POST /api/stats/push` and `GET /api/stats/export`, with or without the allowlist |
| `DEVBOX_TOKEN_FILE` | `<state>/access-token` | Existing token file or generated token location, used by `token` mode and by `DEVBOX_TOKEN_PORT` |
| `DEVBOX_TOKEN_PORT` | unset | Optional second HTTP listener that always uses token auth, whatever `DEVBOX_AUTH_MODE` is. For a private fallback ingress only; never expose it publicly ([token port](#token-port)) |
| `DEVBOX_USER_ACTIONS` | `all` | Where the dashboard may act as the user (answer an agent's prompt, type a line into an idle agent). `all`: on every HTTP listener. `access-only`: only through Cloudflare Access or the auth proxy; the token listener can still view but not act. Recommended with Access ([acting as the user](#acting-as-the-user)) |
| `DEVBOX_SECURE_COOKIE` | unset | Set `1` when HTTPS terminates at a reverse proxy |
| `DEVBOX_LOGIN_DAYS` | unset (`365` on the native macOS install) | Setting `general.login_days`. Days the dashboard login cookie lasts. Unset or `0`: until the browser quits. The cookie holds the access token, so it stays valid until the token changes |
| `DEVBOX_PREVIEW_PORTS` | unset (`7800-7809` on the native macOS install) | Setting `general.preview_ports`. A port range, at most 100 ports, that serves [previews](../api.md#previews) of what sessions listen on. Unset or empty: previews are off. In Docker, publish the same range, as `compose.yaml` shows |
| `DEVBOX_CHROME_SANDBOX` | `0` | Set `1` when the runtime permits Chrome's sandbox namespaces |
| `PLAYWRIGHT_MCP_SANDBOX` | `false` (image) | Playwright MCP launches Chrome with `--no-sandbox`, because the default Docker seccomp profile blocks Chrome's namespaces and the sandbox chroot crashes it. The container is the sandbox, so don't browse untrusted sites in a session that has credentials mounted. Unset it or set `true` where the runtime allows Chrome's sandbox |
| `PLAYWRIGHT_MCP_CONFIG` | `/opt/devbox/config/playwright-mcp.json` (image) | Playwright MCP config: headless Google Chrome with `--disable-dev-shm-usage`, for the small `/dev/shm` in containers. Devbox does not register the Playwright MCP: install it as an agent plugin or server. Codex filters the environment of stdio MCP servers, so add `env_vars = ["PLAYWRIGHT_MCP_SANDBOX", "PLAYWRIGHT_MCP_CONFIG"]` to its `[mcp_servers.playwright]` table |
| `DEVBOX_BROWSER_PANEL` | `1` | Set `0` to turn off the Browser panel (devbox's own Chrome). It is also off when `Xvfb` is missing. Without it the button is hidden and every link opens in the viewer's browser |
| `DEVBOX_BIN_DIR` | unset | Directory of CLI shims put first on every session's `PATH`, instead of the one beside the code. Set by the native macOS install so shims outlive an upgrade |
| `DEVBOX_NATIVE` | unset | Set by the native macOS install: links open with macOS `open`, and the CLI never falls back to an SSH helper relay |
| `DEVBOX_CHROME` | `google-chrome` | Browser executable for a derived image, such as `chromium` on arm64 ([host Chrome](../install/host-chrome.md)) |
| `DEVBOX_SPAWN_LIMIT` | `5` | Most live child sessions one parent may have (spawned or adopted); `0` disables the limit. When unset, `[spawn] limit` in the user config applies (see below), which survives a native upgrade because the installer rewrites the LaunchAgent's environment |
| `DEVBOX_DEFAULT_ENVIRONMENT` | unset (`local`) | Setting `general.default_environment`. Environment from `environments.yaml` used by sessions created in the dashboard and by top-level `devbox spawn`; it is preselected in the new-session form. Child sessions still default to their parent's environment, and `local` stays selectable. The server refuses to start if the name isn't configured |
| `DEVBOX_PUBLIC_URL` | unset (`devbox spawn` prints `http://localhost:$DEVBOX_PORT`) | Public origin, for example `https://devbox.example.com`. Sets `publicHost` in the dashboard config and adds an absolute `view_url` to each session in the API and to `devbox-session --json`; `devbox spawn` prints it too |
| `DEVBOX_SECRETS_PROVIDER` | `openbao` | Setting `secrets.provider`: `openbao` or `vault` (HashiCorp Vault). Both speak the same HTTP API; the provider picks the labels and whether `VAULT_ADDR` counts |
| `DEVBOX_SECRETS_ADDR` | unset | Setting `secrets.addr`. Address of the secrets server the server itself calls, for example `http://openbao.openbao.svc:8200`. Turns on the dashboard's **Log in to OpenBao** (or **Vault**) button ([OpenBao login](../guide/secrets.md#openbao-login-from-the-dashboard)); unset hides it and changes nothing else. `DEVBOX_BAO_ADDR` is the older name and still works. With `provider = "vault"`, an unset value falls back to `VAULT_ADDR` |
| `DEVBOX_SECRETS_NAMESPACE` | unset (`VAULT_NAMESPACE`, else `BAO_NAMESPACE`) | Setting `secrets.namespace`. Sent as `X-Vault-Namespace` on every call to the server (Vault Enterprise, HCP Vault, OpenBao namespaces) |
| `DEVBOX_SECRETS_OIDC_ROLE` | `admin` | Setting `secrets.oidc_role`. OIDC role for the dashboard login. Older name: `DEVBOX_BAO_ROLE` |
| `DEVBOX_SECRETS_OIDC_MOUNT` | `oidc` | Setting `secrets.oidc_mount`. Path of the OIDC auth mount (`auth/<mount>`). Older name: `DEVBOX_BAO_MOUNT` |
| `DEVBOX_BAO_BROKER_URL` | unset | bao-broker API for `devbox bao-elevate`, for example `http://bao-broker-api.bao-broker.svc:8080`. Unset: the command says it isn't configured and does nothing ([Elevated OpenBao access](../guide/secrets.md#elevated-openbao-access-devbox-bao-elevate)) |
| `DEVBOX_SECRETS_K8S_ROLE` | unset | Setting `secrets.k8s_role`. Kubernetes auth role for `devbox bao-elevate` and for reading provider keys outside the personal path ([Which login reads a `bao:` key](providers.md#which-login-reads-a-bao-key)). Older name: `DEVBOX_BAO_K8S_ROLE` |
| `DEVBOX_SECRETS_PROVIDER_PATH` | unset | Setting `secrets.provider_path`. KV v2 path for provider keys that devbox reads and saves with its service account, for example `secret/devbox/providers` ([devbox's own path](providers.md#devboxs-own-path)). Unset: a pasted key goes to your personal path |
| `DEVBOX_BAO_JWT_FILE` | `/etc/devbox-bao/token` | Projected service-account token used for those logins |
| `DEVBOX_SSH_ELEVATED_PATH` | unset | KV v2 path of the privileged SSH key for `devbox ssh-elevated`, for example `secret/devbox-admin/ssh`. Unset: the command needs `--path` ([Privileged SSH](../guide/secrets.md#privileged-ssh-devbox-ssh-elevated)) |
| `DEVBOX_TRUST_PROXY` | unset | Set `1` to honor `X-Forwarded-Proto: https` for the session cookie's `Secure` flag. Off by default because any client can send the header |
| `DEVBOX_CLAUDE_REMOTE_CONTROL` | `1` | Setting `agents.claude_remote_control`. `0`, `false`, `no` or `off` stops devbox from enabling Claude remote control at startup. Devbox sets `remoteControlAtStartup` in `~/.claude/settings.json` (local home at each start, remote targets at bootstrap) only when the key is absent, so a value you set is kept, and a pre-existing file is backed up to `settings.json.pre-devbox`. A symlinked `settings.json` (for example from a dotfiles installer) is never written through; see [Hooks and bootstrap](#hooks-and-bootstrap) |
| `DEVBOX_CLAUDE_IN_CHROME` | `1` | Setting `agents.claude_in_chrome`. `0`, `false`, `no` or `off` stops devbox from turning on Claude in Chrome. Devbox sets `claudeInChromeDefaultEnabled` in `~/.claude.json` (local home at each start, remote targets at bootstrap) only when the key is absent, so a choice made with `/chrome` is kept. A symlinked `~/.claude.json` is never written through. See [Claude in Chrome](../install/host-chrome.md#devboxs-remote-chrome) |
| `DEVBOX_CHROME_DEVICE` | unset | Device ID of the connected browser Claude in Chrome uses by default, exported to sessions as `CLAUDE_CHROME_PAIRED_DEVICE_ID`. Also settable as `paired_device` under `[browser]` in `config.toml`, or `remote_device` / `local_device` to follow `DEVBOX_OPEN_TARGET`. A `CLAUDE_CHROME_PAIRED_DEVICE_ID` already in the environment wins. Remote targets read their own env and config. Find IDs by asking Claude to run `list_connected_browsers`. Choosing your own Chrome widens the trust boundary ([host Chrome](../install/host-chrome.md#choosing-the-browser)) |
| `DEVBOX_TRUSTED_ROOTS` | `$DEVBOX_WORKSPACE` on Kubernetes (`KUBERNETES_SERVICE_HOST` set), otherwise unset | Colon-separated absolute paths. Before a local session starts its Claude agent (dashboard create, `devbox spawn`, restore after a restart; for a remote target, the target's own roots apply, and its home directory is never trusted), devbox marks the session's working directory trusted in `~/.claude.json` when it is a trusted root or under one, so Claude skips the folder trust dialog (Claude stores trust per exact path and does not inherit it from a parent). Symlinks and `..` are resolved first, so nothing outside the roots is ever trusted. Same safety rules as worktree trust: a missing, unparsable or symlinked `~/.claude.json` is left alone and failures never block the session. Empty disables it; unset elsewhere leaves behaviour unchanged. Does not cover a `cd` inside a running session |
| `DEVBOX_NTFY_URL` | unset | [ntfy](https://ntfy.sh) server, for example `https://ntfy.sh` or your own. Unset turns push notifications off ([Push notifications](../guide/notifications.md#push-notifications)) |
| `DEVBOX_NTFY_TOPIC` | unset | ntfy topic to publish to; use a long, unguessable name on a public server. Required together with the URL |
| `DEVBOX_NTFY_TOKEN` | unset | Optional ntfy access token, sent as a bearer token and never logged |
| `DEVBOX_NOTIFY_QUIET_HOURS` | unset | `HH:MM-HH:MM` in the server's local time zone, for example `23:00-07:00` (may span midnight). Nothing is sent in this window, and notifications that would have fired are dropped, not delayed. `attention` events on `GET /api/events` ignore it |
| `DEVBOX_SOCKET` | `/tmp/devbox-control.sock` | Private local CLI socket, mode 0600 |
| `DEVBOX_CODEX_SOCKET` | autodetected | Optional existing local Codex daemon Unix socket |
| `DEVBOX_CA_CERTS` | unset | Path inside the container to an extra PEM CA bundle, such as a corporate TLS-inspection root, which every tool a session runs then trusts ([Corporate proxy and CA bundle](#corporate-proxy-and-ca-bundle)). Startup fails if it is set but unreadable |

`DEVBOX_HOST_PORT` and `DEVBOX_PROJECTS` are Compose substitutions, not application settings. `.env` is ignored by Git and excluded from image builds.

## Persistent directories

Docker uses a home volume at `/home/devbox` and a state volume at `/data`; projects are a bind mount at `/workspace`. Kubernetes uses the `devbox` PVC for `/data/home` and `/data/state`, and the `devbox-workspace` PVC for `/workspace`. UID/GID 1000 must have write access.

The server generates a random access token only if the configured token file does not exist, in `token` mode or whenever `DEVBOX_TOKEN_PORT` is set. Read it using `docker compose exec` or `kubectl exec`; it is not printed into server logs. Tokens must have at least 24 characters.

Agent login state and browser profiles belong to home. Session definitions and notes belong to state. Live processes, open links, and temporary forwards do not survive container replacement. Remote Zellij sessions may remain on the target; reconnect attaches to them if present.

## SSH and kubeconfig mounts

For Docker, add the required mounts through `compose.override.yaml`, which is local configuration and should not contain secret values:

```yaml
services:
  devbox:
    volumes:
      - ./credentials/ssh:/home/devbox/.ssh:ro
      - ./credentials/kubeconfig:/home/devbox/.kube/config:ro
```

Store only the credentials needed for the configured targets. SSH uses `BatchMode=yes`; password prompts are not supported. Populate `known_hosts` before connecting. Kubeconfig exec-auth plugins must also exist in the image.

A mounted SSH key is readable by every session and agent in the container. Point it at an unprivileged account on the target (no sudo, not in `docker` or `admin`), which `scripts/setup-ssh-target.sh` creates on Linux and macOS, and keep any key that can become root out of the mount: see [Privileged SSH](../guide/secrets.md#privileged-ssh-devbox-ssh-elevated).

For Kubernetes, create a Secret separately and mount its kubeconfig at `$HOME/.kube/config` using an overlay. Do not commit the credential contents. A target role typically needs pod listing, `pods/exec`, and only the namespace(s) you intend to manage.

## Observability links

A `kubernetes` environment can name links to show on the page of each session that runs on it, under the session's title: a Grafana dashboard, an Argo CD application, logs, or anything else with a URL. With no `links`, nothing is shown.

```yaml
environments:
  workers:
    type: kubernetes
    namespace: dev
    selector: app=workspace
    container: workspace
    links:
      Grafana: https://grafana.example.com/d/pods?var-namespace={namespace}&var-pod={pod}
      Argo CD: https://argocd.example.com/applications/argocd/workspace
      Logs: https://grafana.example.com/explore?var-pod={pod}
```

| Placeholder | Value |
| --- | --- |
| `{namespace}`, `{container}`, `{context}` | From the target the session connected to. `{context}` is empty for an in-cluster environment |
| `{pod}` | The pod the session is connected to |
| `{environment}` | The environment's name |
| `{session}` | The session's name |

Each value is percent-encoded. Other braces stay as written, so a Grafana Explore URL with JSON in it works, but any other lower-case word in braces is refused as a typo. There can be up to 8 links. A label is up to 40 characters without `=`, and a URL starts with `http://` or `https://` and has no spaces. A bad entry is rejected like any other invalid environment key: the gateway does not start on a bad file, and the Settings page refuses the save. `links` on a `local` or `ssh` environment is an error.

**Settings › Environments** edits them as one `Label = URL` line each. A saved edit shows on open session pages within 15 seconds, with no reconnect. A session whose environment has since been pointed at another host or cluster shows no links.

## Hooks and bootstrap

The container image installs managed agent hooks without changing mounted user config. Remote bootstrap uses user hook configuration and makes a `.pre-devbox` backup of existing JSON settings. If `~/.claude/settings.json` or `~/.codex/hooks.json` (or the `~/.claude` or `~/.codex` directory) is a symlink, bootstrap and startup leave it alone: no hooks, no `remoteControlAtStartup`, no `.pre-devbox` copy next to the link. Bootstrap prints `Skipped: ...` and `devbox doctor` reports `agent_settings.<agent>.state: managed-link` with `hooks: false` and a hint. Add the entries to the file the link points at (see the README's dotfiles section). `devbox doctor` also shows `hooks` and `remote_control` for every target. Review Codex user hooks through `/hooks`; bootstrap does not bypass trust review or approval policies. Pi has no user hook configuration: the managed extension lives in devbox's bundle and is loaded with `--extension` at launch and resume, and through devbox's `pi` shim in a session's `PATH` for manual Pi; so `~/.pi` is never written and standalone Pi is unaffected.

Bootstrap is explicit and repeatable. It checks Python/Zellij first, replaces the helper bundle, replaces only hooks whose command invokes devbox-status, and preserves unrelated settings. A settings file whose content would not change is not rewritten, so a second bootstrap leaves it untouched. Remote targets require Python 3.10 or newer. The hooks and the MCP server run the absolute `python3` bootstrap found on the environment's `path`, so agents started outside devbox on the target (where `python3` may be older) still run them.

On a target, `claude_remote_control` and `claude_in_chrome` (`true` or `false`) on an environment in `environments.yaml` override `DEVBOX_CLAUDE_REMOTE_CONTROL` and `DEVBOX_CLAUDE_IN_CHROME` for that environment's bootstrap. Either way, bootstrap only sets the preference when the user hasn't chosen a value.

To undo bootstrap on a target, run `python3 ~/.local/share/devbox/bootstrap.py --remove` there. It removes devbox's hook groups, the `devbox` MCP server (Claude and Codex), the `devbox@devbox` plugin and marketplace, and devbox's skill links. There is no Pi hook entry to remove: removing the `--extension` argument removes the extension. It keeps `remoteControlAtStartup` and the Claude in Chrome keys, which then read like your own choice. The `.pre-devbox` files hold each file as it was before the first bootstrap.

The helper reports its release version and a protocol number when devbox connects. If the version differs from devbox's own, devbox logs a warning and connects anyway. With `auto_bootstrap: true` on the environment in `environments.yaml` (default `false`), devbox instead re-runs bootstrap once before attaching, so upgrading or rolling back devbox needs no manual step; since bootstrap writes agent hook settings into the target's home, enable it only for targets you are happy to have devbox update. A helper whose protocol is the current one or the one before it is accepted. An older one is refused with an error that names the supported protocols; run `devbox env bootstrap <target>` to update it.

Additions that keep the protocol are announced in the same reply as a list of features, so devbox and its targets can be upgraded separately in either order. An older devbox ignores the list. A newer one uses only the features the helper names, and shows sessions on an older helper without the newer detail. With the `typing` feature, the snapshot request carries the gateway's user-typing lease (holder and seconds left), which the helper stores so its message nudges wait. With the `prompts` and `branch` features, the helper's once-a-second status snapshot carries each agent's pending prompt and the session's branch. The snapshot only reads files the agent hooks already wrote, and takes the branch from the checkout's `.git/HEAD`, which it reads again only when the file changes. It never starts `git` or any other process on the target. With the `usage` feature the snapshot also carries a Claude session's token usage (see [usage.md](../guide/usage.md)). With the `hook-state` feature, the gateway mirrors the session's hand-off status, Needs-me items, newest journal time and resolved `[hooks]` settings to the helper (once a second, only when changed), so the status hooks inject the same state and notices as on a local session. Without it, a remote session's hooks show no state. With the `bao-token` feature, the dashboard's OpenBao login writes its token into the target's home (see below). With the `gh-token` feature, the dashboard's GitHub login is also stored in the target's `gh` ([GitHub login](../guide/github.md#sessions-on-other-targets)). With the `provider-key` feature, the gateway checks provider key references and saves a pasted key with the target's OpenBao login ([Model providers](providers.md#where-bao-references-are-read)). With the `provider-session` feature, the helper starts and resumes Claude Code sessions on a model provider with the key or provider the gateway sends; an older helper is refused such a spawn ([Model providers](providers.md#remote-environments)). With the `signals` feature, each agent in the snapshot also carries its harness version and its hook signals (subagents, compactions, tool failures, checkpoints; see [Agent hooks](hooks.md#signals)). An older helper sends neither, and its sessions show none. With the `pi` feature, the helper also reports its extension and bridge versions: the gateway refuses a Pi launch or model list on a helper without it or with older versions, and asks for `devbox env bootstrap`.

## SSH config under a relocated HOME

On Kubernetes `HOME=/data/home` (the PVC) while the passwd home is `/home/devbox`, and OpenSSH reads `~/.ssh` from the passwd home. At every start `devbox-setup-home` links `/home/devbox/.ssh` to `$HOME/.ssh`, so `~/.ssh/config` on the volume is honored (including `type: ssh` environments). A real directory or a symlink to elsewhere at the passwd home is never replaced; with `HOME` equal to the passwd home (Docker Compose) nothing happens. Other tools that resolve `~` from the passwd home rather than `$HOME` are not covered.

## Skills plugin

The devbox skills (`devbox-browser`, `devbox-msg`, `devbox-notes`, `devbox-spawn`, `devbox-work-manager`, among others in `plugins/devbox/skills/`) ship as a Claude Code plugin from this repository: marketplace `devbox` (`.claude-plugin/marketplace.json`), plugin `devbox`, install id `devbox@devbox`. Both names are a stable public interface. The skills live in `plugins/devbox/skills/` and version with devbox releases.

- **Image:** managed settings declare the marketplace from `/opt/devbox`; startup (`devbox-setup-home`) sets `enabledPlugins["devbox@devbox"]` in `~/.claude/settings.json` only if you have not set it.
- **Remote targets:** bootstrap unpacks the marketplace under `~/.local/share/devbox` and declares and enables it in `~/.claude/settings.json` the same way. Re-running bootstrap replaces the bundle, which is how upgrades reach the skills.
- **Codex** has no marketplace, so `~/.codex/skills/devbox-*` are symlinks into the bundle. Bootstrap and startup re-point only symlinks that already point into a devbox bundle; a real directory or a link to elsewhere is left alone. Old devbox-owned links in `~/.claude/skills` are re-pointed at the bundle until Claude Code lists `devbox@devbox` in `~/.claude/plugins/installed_plugins.json`, then removed, so a session never loses its skills mid-upgrade.
- **Symlinked `settings.json`** (for example managed by dotfiles) is never written through. Add the marketplace and `enabledPlugins` entry there yourself, or install from the published marketplace: `claude plugin marketplace add cvillarr23/devbox` then `claude plugin install devbox@devbox`.

To disable it, run `claude plugin disable devbox@devbox`, or set `"enabledPlugins": {"devbox@devbox": false}` in `~/.claude/settings.json`; devbox keeps that choice. For Codex, delete the `~/.codex/skills/devbox-*` links, though startup recreates any that are missing. Replace a link with your own directory to keep it.

## Current-session detection

`devbox-session` prints the current session name; `devbox-session --json` adds the pane and detection source. `devbox-notes`, `devbox-open`, `devbox forward`, `devbox-msg` and `devbox-status show` use the same resolver, and an explicit `--session NAME` overrides it, except for `devbox-msg send`, whose sender can't be overridden.

Detection tries these in order: the pane a Claude background job is attached from, `DEVBOX_SESSION` (set by the remote relay), `ZELLIJ_SESSION_NAME`, and an exact Codex/Claude thread ID in the session agent registry with a matching live PID and process start time. Missing or ambiguous identity exits nonzero with an actionable error. Working directories and the existence of a single session are never used as guesses. Status hooks keep their silent no-op behavior outside a session.

## MCP server

`app/devbox/cli/mcp_server.py` (run through the `app/mcp_server.py` launcher) is a stdio MCP server that exposes session operations as typed tools. It calls the same functions as the CLI (`devbox/cli/cli.py`), so the control socket, the relay and the validation are shared. The session comes from [current-session detection](#current-session-detection) on every call; outside a devbox session a tool returns an error result.

| Tool | Same as |
|---|---|
| `notes_read`, `notes_append` | `devbox-notes cat`, `append` |
| `open_url` | `devbox-open` |
| `msg_send`, `msg_inbox` | `devbox msg send`, `inbox` (inbox does not acknowledge) |
| `session_spawn` | `devbox spawn` |
| `session_succeed` | `devbox succeed` |
| `session_kill` | `devbox kill`, limited to your own descendants and yourself |
| `widget_get`, `widget_patch` | `devbox widget get`, `patch` |
| `needs_add`, `needs_list`, `needs_done` | `devbox needs add`, `list`, `done` / `dismiss` |
| `journal_add`, `journal_list` | `devbox journal add`, `list` |
| `handoff_write`, `handoff_show` | `devbox handoff write`, `show` |
| `ci_wait` | `devbox wait-ci` (`action`: `add`, `list` or `cancel`) |
| `merge_ok` | `devbox merge-ok` (`sha`, or `revoke`) on a direct child's PR |
| `session_watch` | `devbox watch` (`what`: `child`, `pr` or `run`; `action`: `add`, `list` or `cancel`) |
| `session_attention` | `devbox attention dismiss`, `snooze`, `seen`, `unseen`, `workflow`, on yourself or a descendant |

Delegated-control tools are not exposed yet.

## Settings page

`/settings` in the dashboard (`GET`/`PATCH /api/settings`) shows the gateway-wide settings below with each value's source, and saves changes to `local.toml` next to the user config, never to `config.toml`. A value is resolved as environment variable, then `local.toml`, then `config.toml`, then the default. One set by an environment variable is read-only on the page, which names the variable. Where a setting also takes an older variable name, the new name wins and the page names whichever one set it. A wrong-typed value in a file is ignored and the next layer shows through. The page writes with a small TOML writer: other keys stay, hand-written comments in `local.toml` do not, and a `local.toml` that doesn't parse is left untouched and the save is refused. Saving is a dashboard-only user action like the others in [Acting as the user](#acting-as-the-user): an agent on the control socket can read settings but not change them.

The page has a category list on the left: General, Agents, Attention, Messages, Appearance, Widgets, Integrations, Privacy & security and System. The selected category's cards fill the rest of the width, and its cards are listed under it as jump links. **Filter settings** at the top of the list matches a setting's title, key and description across every category. Each category and card has a link, like `/settings#integrations/github`. On a phone the list comes first and a category opens full screen with a Back link. A saved change that needs a restart shows a strip over the pane, naming the settings, with **Restart gateway**.

**Agents** lists the agent CLIs, whether the gateway finds each on its `PATH`, and Claude's settings. **Integrations** lists the outside services: GitHub, Jira, Vault / OpenBao, Environments, Model providers ([Providers](providers.md)) and Peers. **Widgets** sets the default sidebar for worker and PM sessions: the order (drag a row's handle, or focus it and use the arrow keys), which widgets show and which start folded. A session's own layout menu still changes its own sidebar.

| Setting | Key in `local.toml` | Environment variable | Takes effect |
| --- | --- | --- | --- |
| Default environment | `general.default_environment` | `DEVBOX_DEFAULT_ENVIRONMENT` | After a gateway restart |
| Default workspace | `general.workspace` | `DEVBOX_WORKSPACE` | At once |
| Open target | `general.open_target` | `DEVBOX_OPEN_TARGET` | Sessions started afterwards |
| Login days | `general.login_days` | `DEVBOX_LOGIN_DAYS` | Next login |
| Preview ports | `general.preview_ports` | `DEVBOX_PREVIEW_PORTS` | After a gateway restart |
| Claude remote control | `agents.claude_remote_control` | `DEVBOX_CLAUDE_REMOTE_CONTROL` | After a gateway restart |
| Spawned PR flow | `spawn.pr_flow` | `DEVBOX_SPAWN_PR_FLOW` | Sessions started afterwards |
| PMs approve child plans | `pm.approve_child_plans` | `DEVBOX_PM_APPROVE_CHILD_PLANS` | At once |
| Claude in Chrome | `agents.claude_in_chrome` | `DEVBOX_CLAUDE_IN_CHROME` | After a gateway restart |
| Nudge kinds | `messages.nudge` | none | At once |
| Nudge delay | `messages.nudge_after` | none | At once |
| Batch window | `messages.batch_window` | none | At once |
| Prompt wake delay | `messages.waiting_after` | none | At once |
| PM wake filter (only decisions wake a PM at once; off restores the old digest) | `messages.wake_filter` | none | At once |
| Finished-child rollup wait in seconds (default 180) | `messages.rollup_after` | none | At once |
| Longest rollup in seconds (default 900) | `messages.rollup_max` | none | At once |
| Cold-cache hold in seconds (default 1800) | `messages.cold_hold` | none | At once |
| Show hand-off and open items on start | `hooks.session_state` | none | At once |
| Tell the agent which items you ticked | `hooks.needs_notice` | none | At once |
| Context warning level (tokens, default 150000) | `sessions.context_warn_tokens` | none | At once |
| Context high level (tokens, default 250000) | `sessions.context_high_tokens` | none | At once |
| Auto-compact size for new sessions (tokens, default `250k`, `off` leaves the agent's own window) | `sessions.autocompact` | none | New sessions |
| The same for a PM session (default `off`) | `sessions.autocompact_pm` | none | New sessions |
| Stall threshold in minutes (default 20): a working session with no hook event, todo change or commit shows as stalled, and a done child its PM has not killed as unreaped ([attention](../design/attention.md)) | `attention.stall_minutes` | none | At once |
| Reasons moved to another attention level, like `stalled=needs, done=idle` | `attention.levels` | none | At once |
| Clear done when I view it (off: viewing a done session only marks it seen) | `attention.ack_on_view` | none | At once |
| Context window the badge's percent is measured against (`auto` or tokens) | `sessions.context_window` | none | At once |
| Tell the agent when its context grows costly | `hooks.context_notice` | none | At once |
| Journal reminder at Stop (off by default) | `hooks.journal_reminder` | none | At once |
| Seconds quiet before the reminder | `hooks.journal_after` | none | At once |
| Theme | `appearance.theme` | none | At once |
| Mode | `appearance.mode` | none | At once |
| Density | `appearance.density` | none | At once |
| Update mode | `updates.mode` | `DEVBOX_UPDATES_MODE` | At once |
| Update channel | `updates.channel` | `DEVBOX_UPDATES_CHANNEL` | At once |
| Update check interval | `updates.check_every` | `DEVBOX_UPDATES_CHECK_EVERY` | At once |
| Update window | `updates.window` | `DEVBOX_UPDATES_WINDOW` | At once |
| Tell PMs about updates | `updates.notify_pms` | none | At once |
| Dotfiles checkout path; empty is off ([Dotfiles](../guide/dotfiles.md)) | `dotfiles.path` | none | At once |
| Dotfiles installer, relative to the checkout (default `install.sh`); empty runs none | `dotfiles.installer` | none | At once |
| Dotfiles installer arguments, quoted as in a shell | `dotfiles.installer_args` | none | At once |
| How often a paired gateway sends | `telemetry.push_every` | none | At once |
| Skill names in the Grafana export | `telemetry.export_skill_names` | none | At once |
| Secrets provider | `secrets.provider` | `DEVBOX_SECRETS_PROVIDER` | After a gateway restart |
| Secrets address | `secrets.addr` | `DEVBOX_SECRETS_ADDR` or `DEVBOX_BAO_ADDR` | After a gateway restart |
| Secrets namespace | `secrets.namespace` | `DEVBOX_SECRETS_NAMESPACE` | After a gateway restart |
| OIDC role | `secrets.oidc_role` | `DEVBOX_SECRETS_OIDC_ROLE` or `DEVBOX_BAO_ROLE` | After a gateway restart |
| OIDC mount | `secrets.oidc_mount` | `DEVBOX_SECRETS_OIDC_MOUNT` or `DEVBOX_BAO_MOUNT` | After a gateway restart |
| Kubernetes auth role | `secrets.k8s_role` | `DEVBOX_SECRETS_K8S_ROLE` or `DEVBOX_BAO_K8S_ROLE` | Next `devbox bao-elevate` or provider key read |
| Provider key path | `secrets.provider_path` | `DEVBOX_SECRETS_PROVIDER_PATH` | At once |
| Default sidebar layout per level (Settings → Widgets, or a session's layout menu) | `widgets.layout` | none | At once |
| Panes new sessions start with ([Session layouts](#session-layouts)) | `sessions.layouts` | none | New sessions |

Privacy & security also has **Security** (auth mode, `DEVBOX_USER_ACTIONS`, and **Rotate access token**, which signs every other browser out). System has **Dotfiles** ([status and sync](../guide/dotfiles.md)), **About** (version, install type, the log location and `devbox doctor` output) and **Restart gateway**. Restart ends the process; launchd (`KeepAlive`) or the container restart policy starts it again, and sessions, which live in Zellij, are reattached. Rotating the token and restarting are dashboard-only user actions like saving a setting.

### Session layouts

Settings → General → **Session layouts** picks the panes a new session starts with, for each kind:

| Kind | Which sessions | Default |
| --- | --- | --- |
| `child` | Spawned by another session | `one` |
| `pm` | Spawned with `--workflow pm`, with or without a parent | `three` |
| `manual` | Started by hand: from the dashboard, a top-level spawn, or a scratch shell | `three` |

`one` is the agent alone. `three` is the agent beside a shell and `htop` (`top` without it). A custom layout puts up to 4 panes, each a shell or a command, stacked to the right of the agent, and gives the agent 30 to 90 percent of the width. The agent pane is always there, first. Settings refuses an invalid layout with the reason, and an invalid value written into a config file is ignored.

```toml
[sessions]
layouts = '{"child": "logs", "custom": {"logs": {"agent_width": 70, "side": [{"command": ""}, {"command": "tail -f app.log"}]}}}'
```

A layout's commands run in the sessions that use it, on the gateway or on a remote target. Only the dashboard can save the setting (an agent on the control socket can't), along with anyone who can edit the config files.

A session keeps the layout it was created with: resume, restore after a gateway or pod restart, and a hand-over to a successor all use it, whatever the setting says by then, and a session that later becomes a PM keeps it too. Sessions from before this setting keep three panes. A remote target whose helper predates it also gives three panes until it is updated (`devbox env bootstrap <name>`).

**Environments** lists every target with the file it comes from and has **Test**, **Bootstrap** and **Doctor** for each one. Test reaches the target (for Kubernetes, finds its one ready pod), prints its `python3` version and greets the helper without installing anything; when the helper is missing or another release it says so, and Bootstrap installs or updates it (the same as `devbox env bootstrap <name>`). Doctor shows `devbox doctor` as the target's helper sees it.

**Add environment** and **Edit** write `$DEVBOX_STATE_DIR/environments.local.yaml`, never `DEVBOX_ENVIRONMENTS`, which is often a read-only mount (compose, a ConfigMap) or a tracked file with comments. An entry there replaces the environments file's entry of the same name; **Copy to edit** on a file entry starts one. Removing it brings the file's entry back. An entry of the environments file itself can't be removed from the page: edit that file. The form covers the keys devbox reads: `host`, or `context`, `namespace`, `selector` and `container`, plus `path`, `links` ([Observability links](#observability-links)), `auto_bootstrap`, the per-environment `claude_remote_control` and `claude_in_chrome` overrides, and `default_provider` (see [Model providers](providers.md#default-provider-per-environment)). The built-in `local` environment has an **Edit** for its default provider only. Changes apply to new sessions and reconnects at once; connected sessions keep their connection. The page refuses to remove the default environment or one that sessions use. Saving and removing are dashboard-only user actions; Test is dashboard-only, and Bootstrap stays open to `devbox env bootstrap` over the control socket.

**Providers** lists the model providers under `[providers.<id>]` in `config.toml` and `local.toml`, with a badge for whether each key reference resolves. **Add provider** starts from a preset (OpenCode Go, OpenCode, OpenRouter, Ollama or another compatible URL). The key is a reference (`env:VAR` or `bao:path#field`) or `none`. With `[secrets]` set, a pasted key is saved to your own OpenBao or Vault path and only its reference is stored. An OpenRouter provider can have a daily, weekly or monthly [spending limit](providers.md#spending-limit), and its row shows how much is used. It can also [pick a low-cost model by itself](providers.md#automatic-model), within limits set in the same table. Saves go to `local.toml` and send the listing's version, so a write based on an outdated listing is refused and the list reloads. Saving and removing are dashboard-only user actions, and listing is dashboard-only because the key checks use your OpenBao login. Fields, references, the policy the personal path needs, and the API are in [Model providers](providers.md).

**Peers** is a placeholder until gateway pairing ships.

The native macOS install no longer exports `DEVBOX_OPEN_TARGET` or `DEVBOX_LOGIN_DAYS`; their defaults there are `local` and `365`, so the page can change them. A Mac installed earlier keeps the exported values, which show as set by the environment until the install is upgraded and the launchd job reloaded.

## Context cost warning

A Claude session whose context reaches `sessions.context_warn_tokens` tokens shows a warning badge with the context size and the least a further turn costs, on its card, its PM rail row and its top bar. The levels are absolute token counts, not a share of the window, because every turn resends the whole context and costs more as it grows. At `sessions.context_high_tokens` the badge turns red. The badge shows for every session. Only a PM (a session with children) gets the agent notice, one terse line per level: at the warning level the context size and what a turn costs (a warm turn and a cold wake after the cache expired), and at the high level the same plus the rule to hand off with `devbox succeed` at the next milestone, when the current wave's PRs have merged and their children have ended, without asking the user. Each fires once per crossing. The actions menu suggests **Hand off to a new session…** only for a PM; a worker's agent auto-compacts, near the window or at `sessions.autocompact` (see [Auto-compaction](#auto-compaction)). `hooks.context_notice` turns the notice off. Devbox only warns and never hands off for you. The percent on the badge is the share of the window, which comes from `sessions.context_window`: `auto` (the default) takes 1M for Opus 5, Sonnet 5 and Fable 5, when the session's launch model ends in `[1m]` or when its context is already past 200k, and 200k otherwise; a number such as `1000000` overrides that. The window never moves the levels. An older `sessions.context_warn` or `sessions.context_high` percent in `config.toml` is ignored. The agent's notice reads only the end of the transcript, so a long session costs no more to check. A remote session gets the same badge: the gateway applies its own levels and window settings, and the launch model it recorded, to the usage the target's helper reports.

## Auto-compaction

Every turn resends the whole context, so a turn costs more as the context grows, even though the price per token is flat. Claude Code compacts on its own only near the window, which on a 1M model is several hundred K tokens, so a worker that relies on it pays several times per turn what it would at 150K to 250K. `sessions.autocompact` sets the size, in tokens (`250k`, `250000`, from 100k to 1M), where a new Claude or Codex session compacts itself; it is `250k` by default. `sessions.autocompact_pm` is the same for a session spawned with the `pm` workflow, and it is `off` by default: a PM hands off to a new session instead, and compaction drops what it knows of its children. `off` sets nothing and leaves the agent's own window. Pi is not passed an autocompact setting and keeps Pi's own window. A provider can set its own `autocompact` in Settings > Providers, in the same format. When set, it replaces both session settings for sessions on that provider and is still capped at the chosen model's context; `off` leaves the agent's window up to a known context. The order is the provider's value, then the role's setting, then the model's context.

The value is read when a session is spawned and kept with it, so a change reaches new sessions only, and a restarted or reconnected session keeps the size it started with. On a remote target the gateway sends the value with the spawn request; a helper from before this setting ignores it and the agent keeps its own window. For Claude it is the `CLAUDE_CODE_AUTO_COMPACT_WINDOW` environment variable (pinned Claude Code 2.1.358 reads it, and a value you already export wins); for Codex it is `-c model_auto_compact_token_limit=N`. `devbox doctor` shows the sizes new worker and PM sessions get, and the support report has an `autocompact` line for each.

## Acting as the user

Two routes type into an agent's terminal on the user's behalf:

- `POST /api/sessions/{name}/prompts/{id}/answer` answers a pending prompt (a permission, a question, a plan approval, folder trust). Body: `{"choice": "yes"}`, `{"choice": "no_note", "text": "…"}` or `{"answers": {"<question>": "<label>"}}`.
- `POST /api/sessions/{name}/input` types one line into an agent that is idle or done: `{"text": "…", "pane"?: "0"}`.

Both return `200 {"result": "delivered"}`, `409 {"error": "stale", "prompt": <current prompt or null>, "reason"}` when the prompt was already answered or the screen no longer shows it, `423 {"error": "busy", "reason"}` while another answer holds the prompt or the user is typing into that session, `503 {"error": "target offline"}` when a remote target isn't connected (never queued), `503 {"error": <reason>}` when the terminal couldn't be read or typed into, and `501` when the target's helper is too old to answer (update it with `devbox env bootstrap`). A delivery that stopped at the terminal also has `typed`: what was already typed, for example `["Size: Small"]`, or `[]` for nothing. An older helper leaves it out.

An answer the terminal refused also prints one line to the gateway's log, for example `Answer refused in my-session: type=question code=option size=45x12`. It has the session, the prompt type, why it was refused and the pane's size, but no text from the screen or the question. `unknown` stands for a part that isn't known, as with an older helper. `busy` isn't logged.

Delivery types only what the screen confirms. It claims the prompt by id, dumps the agent's pane, checks the dialog's text and the label next to the key it is about to press, and repeats that check before every keystroke. When a short terminal hides the option, it moves the cursor until the option shows. A mismatch types nothing more. Answers and message nudges share one lock per session, so a nudge never lands inside an answer. For a remote session the same steps run in the target's helper, next to its Zellij.

Who can call them:

- Both routes are refused on the Unix socket, which agents and the `devbox` CLI use, and need an `Origin` header matching the host, a JSON body and the listener's auth. The `devbox` CLI, the MCP server and the remote helper's request queue have no operation that reaches them, and the helper accepts `answer` and `input` only from the gateway's own connection.
- An agent that can read the gateway's token file can call the HTTP API as the user. That is the case for sessions in the gateway's own environment (`local`), which run as the same Unix user. With Cloudflare Access or the auth proxy in front, set `DEVBOX_USER_ACTIONS=access-only` so the token listener can't act. Sessions in a separate runtime (a workers pod or an ssh target) never see the token.
- On a remote target an agent can write any pane's prompt record, so the record is never trusted to describe the screen: without the matching dialog on screen, nothing is typed.

Every attempt, including stale, busy and failed ones, appends a `user_action` record to the target session's event log (`devbox events --type user_action`), with the viewer (the Access email, or `token`/`proxy`), the listener policy, the choice, any text the user typed (capped at 2 KiB), and `typed` when the answer stopped part way. An answer sent from a PM's page is copied to the PM's log too. The other actions you take from the dashboard or a desktop client, such as sending a message, adopting or detaching a session, or adding a child to a PM, record the same viewer in their `user_action` records. A desktop client that sends `X-Devbox-Client: desktop/<version>` is recorded as `client` ([HTTP API](../api.md#client-identity)).

## Network behavior

Only the HTTP gateway is exposed (plus its token port, if `DEVBOX_TOKEN_PORT` is set). Individual ttyd servers, VNC, websockify, and remote port forwards listen on container loopback. Preview ports (`DEVBOX_PREVIEW_PORTS`, off in a container unless set) listen like the gateway and require the access token. SSH and Kubernetes exec connections originate from devbox. Remote helpers do not expose an inbound network listener.

Browser requests and remote forwarding use argument lists and quoted SSH commands. Environment targets come from operator-mounted configuration; the API does not accept arbitrary backend addresses. HTTP requests reject cross-origin mutations, and each viewer must claim a link before acknowledging it.

Behind a reverse proxy, forward the public `Host` header unchanged. The cross-origin check compares the `Origin` header's host with `Host`, so a proxy that rewrites `Host` to the upstream address makes every mutation fail with 403. When TLS ends at the proxy, set `DEVBOX_TRUST_PROXY=1` (with the proxy sending `X-Forwarded-Proto`) or `DEVBOX_SECURE_COOKIE=1` so the login cookie is `Secure`.

A PM session's page follows its children through one long-lived server-sent event stream (`GET /api/sessions/{name}/tree/events`). The response sets `X-Accel-Buffering: no` and `Cache-Control: no-store`, and sends a comment line every 25 seconds, under the usual 100-second proxy idle timeout. A proxy that buffers responses regardless of that header delays every update, so turn buffering off for `/api/`. Browsers allow about six HTTP/1.1 connections per host. Over HTTP/2, which most TLS front ends speak, streams share one connection. Over plain HTTP/1.1, several PM tabs plus their terminal WebSockets can reach that limit, and further requests then wait.

Native clients follow every session through `GET /api/events`, the same kind of stream with no root. It sends a `snapshot` of every session, then `patch`, `action`, `link` (a queued local link, without its URL) and `attention` (a session is waiting or done) events, with the same headers and heartbeat. PM pages and these streams together are capped at 64 open streams; the next one gets `503`. The events are described in [design/pm-workspace.md](../design/pm-workspace.md#server-sent-events).

In `proxy` authentication mode, protect the whole gateway, including `/s/`, `/browser/`, and `/api/`, with the upstream authentication layer. There is no token form: `/login` redirects to the dashboard (the [token port](#token-port), if set, keeps its own). For local trials, use the default token mode and port-forwarding.

`cloudflare-access` mode removes the token form and verifies the Access JWT on every HTTP request and WebSocket upgrade, including `/s/`, `/browser/`, and `/api/`. The JWT comes from the `Cf-Access-Jwt-Assertion` header, falling back to the `CF_Authorization` cookie. Devbox checks the RS256 signature against the team's keys at `https://<team domain>/cdn-cgi/access/certs`, plus `aud`, `iss=https://<team domain>`, `exp` and `nbf` with 30 seconds of leeway. Keys are cached by `kid`; an unknown `kid` triggers a refetch, at most once every 30 seconds, and devbox rejects every request while it has no keys. Unlike `proxy` mode, a request that bypasses Access, such as one sent straight to the ClusterIP from another pod, gets `401`. `/healthz` stays open for probes. Startup fails if the team domain or AUD is missing. The pod must be able to reach the team domain over HTTPS.

## Telemetry

Telemetry is off by default, and today devbox sends nothing. What a paired install would send, what is never sent, and the settings that turn it off are in [the telemetry guide](../guide/telemetry.md#turning-it-on-and-off). `DEVBOX_TELEMETRY` and `DO_NOT_TRACK` are listed there; `telemetry.push_every` (`1h` or `24h`) is on the Settings page. `telemetry.export_skill_names` (default `false`), on the same card, lets the [Grafana export](../guide/telemetry.md#skill-names) name your private skills. `[telemetry] locked = true` stops the dashboard changing either. `telemetry.enabled` (`[telemetry] enabled`) has no control there: it counts only on a locked machine (`[telemetry] locked = true`). devbox never adds a telemetry variable to a session's environment.

## Corporate proxy and CA bundle

Behind a corporate proxy, set the usual variables in `.env` (Docker) or the pod's `env` (Kubernetes): `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY`, in either case. Mount the proxy's CA bundle into the container and point `DEVBOX_CA_CERTS` at it:

```yaml
# compose.override.yaml
services:
  devbox:
    volumes:
      - ~/certs/corp-root.pem:/etc/devbox/ca.pem:ro
```

```sh
# .env
HTTPS_PROXY=http://proxy.corp.example:3128
HTTP_PROXY=http://proxy.corp.example:3128
NO_PROXY=.corp.example
DEVBOX_CA_CERTS=/etc/devbox/ca.pem
```

At each start, the entrypoint (and a workers pod's entrypoint) does the following before the server starts. Sessions inherit the result:

- It copies each proxy variable to its other case, since curl reads only lower case and other tools only upper case.
- It appends `localhost,127.0.0.1,::1` to `NO_PROXY`, because devbox calls itself over loopback.
- It sets `NODE_USE_ENV_PROXY=1` so plain Node honours the proxy.
- With `DEVBOX_CA_CERTS`, it writes `<state>/ca-bundle.pem`, the system bundle followed by your PEM, and points the following variables at it:
  - `SSL_CERT_FILE` (OpenSSL, Python, Codex);
  - `REQUESTS_CA_BUNDLE` (Python `requests`);
  - `CURL_CA_BUNDLE`;
  - `GIT_SSL_CAINFO`;
  - `PIP_CERT`;
  - `NPM_CONFIG_CAFILE`;
  - `CODEX_CA_CERTIFICATE`.
- `NODE_EXTRA_CA_CERTS` (Claude Code, Node) points at your PEM alone, since Node adds it to its built-in store.

A variable you set yourself is never overridden. Claude Code and Codex read the proxy variables themselves. The CA needs no image rebuild, and nothing is written outside the state directory.

Limits:

- The in-container Chrome uses its own NSS store and does not trust the extra CA. Sites behind TLS inspection show a certificate warning there.
- `docker compose exec` shells don't run the entrypoint, so they don't get these variables. Session terminals do.
- Remote SSH and Kubernetes targets use their own environment.
- Claude in Chrome needs `bridge.claudeusercontent.com:443` allowed by the proxy ([host Chrome](../install/host-chrome.md)).

## GitHub login

**Settings → Integrations → GitHub** logs the gateway's `gh` in through `gh auth login --web` ([GitHub login](../guide/github.md)). It has no settings of its own. `GH_TOKEN` or `GITHUB_TOKEN` in the gateway's environment wins over the stored login, and the page then turns off **Log in** and **Log out**. `GH_CONFIG_DIR`, if set, moves the stored login as it does for any `gh`.

## Token port

`DEVBOX_TOKEN_PORT` (for example `7681`) opens a second TCP listener next to `DEVBOX_PORT`. It is meant for a private fallback route, such as a Tailscale operator Ingress on the tailnet, that still works when Cloudflare or Access is down. The main port keeps its `DEVBOX_AUTH_MODE`; the token port always uses token auth: the `devbox_session` cookie or an `Authorization: Bearer` header, with the `/login` form for browsers. An Access JWT is neither needed nor accepted there.

Devbox picks the policy from the local port the connection was accepted on, never from `Host`, `X-Forwarded-*` or any other header, so a request to the main port can't reach token auth or `/login` in `cloudflare-access` mode. The cross-origin `Origin` check and the JSON content-type check apply on both ports. Startup creates the token file if needed and fails if the port is invalid or equals `DEVBOX_PORT`. When unset, only `DEVBOX_PORT` listens and nothing changes.

Don't publish the token port through a public ingress, tunnel or `LoadBalancer`: the token is then the only thing between the internet and a shell. Route only a private network to it, and rotate the token by replacing the token file and restarting.

## Runtime profiles

Compose selects `config/seccomp-docker.json` and the named `devbox-workspace`
AppArmor profile. Kubernetes selects the corresponding OCI profile
`devbox.json` from the kubelet's seccomp directory and the same AppArmor name.
The provided installer loads only these named profiles; it does not change
global kernel settings, add outer capabilities, or bypass agent approval policies.
`devbox.json` covers amd64 and arm64 nodes. The installer copies it, so after an
upgrade that changes the profile, run the installer on each node again.

`DEVBOX_APPARMOR_PROFILE` chooses the Compose AppArmor profile. On hosts without
AppArmor, use `unconfined`; the custom seccomp filter and Codex's own sandbox
remain enabled. Kubernetes nodes must have the OCI profile installed before
scheduling this workload. Docker Desktop on macOS has no AppArmor: use
`unconfined` there, with the custom seccomp profile, which covers both amd64
and arm64. `devbox doctor` reports the CPU architecture, the AppArmor label
and seccomp mode the container actually runs with, whether actual sandbox
execution succeeds, tool versions and hook permissions. For Codex and Claude
Code it also shows the latest published npm version and flags a stale pin
(`latest`/`stale`; omitted when offline).

## Agent versions

The image pins Codex and Claude Code (`CODEX_VERSION`, `CLAUDE_VERSION` in the
Dockerfile) under the root-owned `/usr/local` npm prefix, and sessions run as
UID 1000, so agent self-update cannot work. It is disabled instead:
`DISABLE_AUTOUPDATER=1` in the image environment and in
`/etc/claude-code/managed-settings.json`, and
`check_for_update_on_startup = false` in `/etc/codex/config.toml`. To update an
agent, bump its pin and cut a release; `devbox doctor` shows when a pin is stale.
Pi is neither installed nor upgraded by devbox: install Pi on the target yourself
(at least 1.12.0), and `devbox doctor` reports its executable, version, managed
extension path and version, configured provider kinds (configured or not, never
credentials) and whether process detection works.

## Extra packages

Sessions and agents run as UID 1000 without `sudo` on purpose. Anything
installed outside the home folder is lost when the container or pod is replaced.
A tool every session needs belongs in the image: add its Debian package to the
`apt-get install` line in the `Dockerfile`, or build a derived image, so it
ships on amd64 and arm64 with the release.

To install one Debian package for a session, unpack it into the home folder as
the session user. No root is needed:

```sh
pkg=$(mktemp -d)
mkdir -p "$pkg/apt/lists/partial" "$pkg/apt/cache/archives/partial" \
  "$pkg/unpacked" ~/.local/bin
apt-get update \
  -o Dir::State::Lists="$pkg/apt/lists" \
  -o Dir::Cache="$pkg/apt/cache"
(cd "$pkg" && apt-get download \
  -o Dir::State::Lists="$pkg/apt/lists" \
  -o Dir::Cache="$pkg/apt/cache" hello)
dpkg-deb -x "$pkg"/hello_*.deb "$pkg/unpacked"
install -m755 "$pkg/unpacked/usr/bin/hello" ~/.local/bin/
rm -rf "$pkg"
```

`~/.local/bin` is already on the session `PATH` and lives in the home volume.
The commands use `hello` as an example; replace it with the package and binary
you need. Some packages keep the program in `bin/` rather than `usr/bin/`,
`nano` among them: install `"$pkg/unpacked/bin/nano"` instead. The first
command creates a fresh temporary folder for the working files and the last
removes it, leaving only the installed program. `apt-get` prints a harmless
`Permission denied` warning while cleaning `/var/cache/apt/archives/partial`;
the download still succeeds. Two limits apply: `dpkg-deb -x` runs no package
install scripts (`postinst`), so a package that relies on them will not finish
setting itself up, and the shared libraries the program needs must already be
in the image, or unpacked and on the library path (`LD_LIBRARY_PATH`) the same
way.
