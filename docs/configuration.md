# Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEVBOX_PORT` | `7680` | Container HTTP port |
| `DEVBOX_BIND_HOST` | `0.0.0.0` | Address the HTTP listeners bind. The native macOS install sets `127.0.0.1` ([native macOS](macos-native.md)) |
| `DEVBOX_STATE_DIR` | `/data` | Notes, runtime registry, and generated access token |
| `DEVBOX_WORKSPACE` | `/workspace` | Setting `general.workspace`. Session starting directory. A remote session with no directory starts in the target's `DEVBOX_WORKSPACE` when set, otherwise its home directory; restoring a remote session whose directory was removed starts in the nearest existing parent |
| `DEVBOX_ENVIRONMENTS` | `/etc/devbox/environments.yaml` | Named target configuration. Environments added on the Settings page go to `environments.local.yaml` in `DEVBOX_STATE_DIR` and replace entries of the same name |
| `DEVBOX_OPEN_TARGET` | `auto` (`local` on the native macOS install) | Setting `general.open_target`. Destination used by `BROWSER` and `xdg-open`: `auto` opens localhost and cluster-internal URLs (`*.svc`, `*.cluster.local`, `*.internal`) in devbox's Chrome and everything else in the viewer's browser; `local` or `remote` forces one |
| `DEVBOX_AUTH_MODE` | `token` | `token` login, `proxy` for externally authenticated access, or `cloudflare-access` to verify the Cloudflare Access JWT |
| `DEVBOX_ACCESS_TEAM_DOMAIN` | unset | `cloudflare-access` only, required: team domain, e.g. `myteam.cloudflareaccess.com` |
| `DEVBOX_ACCESS_AUD` | unset | `cloudflare-access` only, required: Access application AUD tag; comma-separated to accept several applications |
| `DEVBOX_ACCESS_EMAILS` | unset | `cloudflare-access` only, optional: comma-separated allowlist matched case-insensitively against the JWT `email` claim |
| `DEVBOX_TOKEN_FILE` | `<state>/access-token` | Existing token file or generated token location, used by `token` mode and by `DEVBOX_TOKEN_PORT` |
| `DEVBOX_TOKEN_PORT` | unset | Optional second HTTP listener that always uses token auth, whatever `DEVBOX_AUTH_MODE` is. For a private fallback ingress only; never expose it publicly ([token port](#token-port)) |
| `DEVBOX_USER_ACTIONS` | `all` | Where the dashboard may act as the user (answer an agent's prompt, type a line into an idle agent). `all`: on every HTTP listener. `access-only`: only through Cloudflare Access or the auth proxy; the token listener can still view but not act. Recommended with Access ([acting as the user](#acting-as-the-user)) |
| `DEVBOX_SECURE_COOKIE` | unset | Set `1` when HTTPS terminates at a reverse proxy |
| `DEVBOX_LOGIN_DAYS` | unset (`365` on the native macOS install) | Setting `general.login_days`. Days the dashboard login cookie lasts. Unset or `0`: until the browser quits. The cookie holds the access token, so it stays valid until the token changes |
| `DEVBOX_CHROME_SANDBOX` | `0` | Set `1` when the runtime permits Chrome's sandbox namespaces |
| `PLAYWRIGHT_MCP_SANDBOX` | `false` (image) | Playwright MCP launches Chrome with `--no-sandbox`, because the default Docker seccomp profile blocks Chrome's namespaces and the sandbox chroot crashes it. The container is the sandbox, so don't browse untrusted sites in a session that has credentials mounted. Unset it or set `true` where the runtime allows Chrome's sandbox |
| `PLAYWRIGHT_MCP_CONFIG` | `/opt/devbox/config/playwright-mcp.json` (image) | Playwright MCP config: headless Google Chrome with `--disable-dev-shm-usage`, for the small `/dev/shm` in containers. Devbox does not register the Playwright MCP: install it as an agent plugin or server. Codex filters the environment of stdio MCP servers, so add `env_vars = ["PLAYWRIGHT_MCP_SANDBOX", "PLAYWRIGHT_MCP_CONFIG"]` to its `[mcp_servers.playwright]` table |
| `DEVBOX_BROWSER_PANEL` | `1` | Set `0` to turn off the Browser panel (devbox's own Chrome). It is also off when `Xvfb` is missing. Without it the button is hidden and every link opens in the viewer's browser |
| `DEVBOX_BIN_DIR` | unset | Directory of CLI shims put first on every session's `PATH`, instead of the one beside the code. Set by the native macOS install so shims outlive an upgrade |
| `DEVBOX_NATIVE` | unset | Set by the native macOS install: links open with macOS `open`, and the CLI never falls back to an SSH helper relay |
| `DEVBOX_CHROME` | `google-chrome` | Browser executable for a derived image, such as `chromium` on arm64 ([host Chrome](host-chrome.md)) |
| `DEVBOX_SPAWN_LIMIT` | `5` | Most live child sessions one parent may have (spawned or adopted); `0` disables the limit. When unset, `[spawn] limit` in the user config applies (see below), which survives a native upgrade because the installer rewrites the LaunchAgent's environment |
| `DEVBOX_DEFAULT_ENVIRONMENT` | unset (`local`) | Setting `general.default_environment`. Environment from `environments.yaml` used by sessions created in the dashboard and by top-level `devbox spawn`; it is preselected in the new-session form. Child sessions still default to their parent's environment, and `local` stays selectable. The server refuses to start if the name isn't configured |
| `DEVBOX_PUBLIC_URL` | unset (`devbox spawn` prints `http://localhost:$DEVBOX_PORT`) | Public origin, for example `https://devbox.example.com`. Sets `publicHost` in the dashboard config and adds an absolute `view_url` to each session in the API and to `devbox-session --json`; `devbox spawn` prints it too |
| `DEVBOX_SECRETS_PROVIDER` | `openbao` | Setting `secrets.provider`: `openbao` or `vault` (HashiCorp Vault). Both speak the same HTTP API; the provider picks the labels and whether `VAULT_ADDR` counts |
| `DEVBOX_SECRETS_ADDR` | unset | Setting `secrets.addr`. Address of the secrets server the server itself calls, for example `http://openbao.openbao.svc:8200`. Turns on the dashboard's **Log in to OpenBao** (or **Vault**) button ([OpenBao login](#openbao-login-from-the-dashboard)); unset hides it and changes nothing else. `DEVBOX_BAO_ADDR` is the older name and still works. With `provider = "vault"`, an unset value falls back to `VAULT_ADDR` |
| `DEVBOX_SECRETS_NAMESPACE` | unset (`VAULT_NAMESPACE`, else `BAO_NAMESPACE`) | Setting `secrets.namespace`. Sent as `X-Vault-Namespace` on every call to the server (Vault Enterprise, HCP Vault, OpenBao namespaces) |
| `DEVBOX_SECRETS_OIDC_ROLE` | `admin` | Setting `secrets.oidc_role`. OIDC role for the dashboard login. Older name: `DEVBOX_BAO_ROLE` |
| `DEVBOX_SECRETS_OIDC_MOUNT` | `oidc` | Setting `secrets.oidc_mount`. Path of the OIDC auth mount (`auth/<mount>`). Older name: `DEVBOX_BAO_MOUNT` |
| `DEVBOX_BAO_BROKER_URL` | unset | bao-broker API for `devbox bao-elevate`, for example `http://bao-broker-api.bao-broker.svc:8080`. Unset: the command says it isn't configured and does nothing ([Elevated OpenBao access](#elevated-openbao-access-devbox-bao-elevate)) |
| `DEVBOX_SECRETS_K8S_ROLE` | unset | Setting `secrets.k8s_role`. Kubernetes auth role for the baseline login (`POST /v1/auth/kubernetes/login`). Older name: `DEVBOX_BAO_K8S_ROLE` |
| `DEVBOX_BAO_JWT_FILE` | `/etc/devbox-bao/token` | Projected service-account token used for that login |
| `DEVBOX_SSH_ELEVATED_PATH` | unset | KV v2 path of the privileged SSH key for `devbox ssh-elevated`, for example `secret/devbox-admin/ssh`. Unset: the command needs `--path` ([Privileged SSH](#privileged-ssh-devbox-ssh-elevated)) |
| `DEVBOX_TRUST_PROXY` | unset | Set `1` to honor `X-Forwarded-Proto: https` for the session cookie's `Secure` flag. Off by default because any client can send the header |
| `DEVBOX_CLAUDE_REMOTE_CONTROL` | `1` | Setting `agents.claude_remote_control`. `0`, `false`, `no` or `off` stops devbox from enabling Claude remote control at startup. Devbox sets `remoteControlAtStartup` in `~/.claude/settings.json` (local home at each start, remote targets at bootstrap) only when the key is absent, so a value you set is kept, and a pre-existing file is backed up to `settings.json.pre-devbox`. A symlinked `settings.json` (for example from a dotfiles installer) is never written through; see [Hooks and bootstrap](#hooks-and-bootstrap) |
| `DEVBOX_CLAUDE_IN_CHROME` | `1` | Setting `agents.claude_in_chrome`. `0`, `false`, `no` or `off` stops devbox from turning on Claude in Chrome. Devbox sets `claudeInChromeDefaultEnabled` in `~/.claude.json` (local home at each start, remote targets at bootstrap) only when the key is absent, so a choice made with `/chrome` is kept. A symlinked `~/.claude.json` is never written through. See [Claude in Chrome](host-chrome.md#devboxs-remote-chrome) |
| `DEVBOX_CHROME_DEVICE` | unset | Device ID of the connected browser Claude in Chrome uses by default, exported to sessions as `CLAUDE_CHROME_PAIRED_DEVICE_ID`. Also settable as `paired_device` under `[browser]` in `config.toml`, or `remote_device` / `local_device` to follow `DEVBOX_OPEN_TARGET`. A `CLAUDE_CHROME_PAIRED_DEVICE_ID` already in the environment wins. Remote targets read their own env and config. Find IDs by asking Claude to run `list_connected_browsers`. Choosing your own Chrome widens the trust boundary ([host Chrome](host-chrome.md#choosing-the-browser)) |
| `DEVBOX_TRUSTED_ROOTS` | `$DEVBOX_WORKSPACE` on Kubernetes (`KUBERNETES_SERVICE_HOST` set), otherwise unset | Colon-separated absolute paths. Before a local session starts its Claude agent (dashboard create, `devbox spawn`, restore after a restart; for a remote target, the target's own roots apply, and its home directory is never trusted), devbox marks the session's working directory trusted in `~/.claude.json` when it is a trusted root or under one, so Claude skips the folder trust dialog (Claude stores trust per exact path and does not inherit it from a parent). Symlinks and `..` are resolved first, so nothing outside the roots is ever trusted. Same safety rules as worktree trust: a missing, unparsable or symlinked `~/.claude.json` is left alone and failures never block the session. Empty disables it; unset elsewhere leaves behaviour unchanged. Does not cover a `cd` inside a running session |
| `DEVBOX_NTFY_URL` | unset | [ntfy](https://ntfy.sh) server, for example `https://ntfy.sh` or your own. Unset turns push notifications off ([Push notifications](#push-notifications)) |
| `DEVBOX_NTFY_TOPIC` | unset | ntfy topic to publish to; use a long, unguessable name on a public server. Required together with the URL |
| `DEVBOX_NTFY_TOKEN` | unset | Optional ntfy access token, sent as a bearer token and never logged |
| `DEVBOX_NOTIFY_DONE_AFTER` | `120s` | A session that finishes is announced only if it worked at least this long. Accepts `90`, `120s`, `5m`, `1h` |
| `DEVBOX_NOTIFY_QUIET_HOURS` | unset | `HH:MM-HH:MM` in the server's local time zone, for example `23:00-07:00` (may span midnight). Nothing is sent in this window, and notifications that would have fired are dropped, not delayed |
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

A mounted SSH key is readable by every session and agent in the container. Point it at an unprivileged account on the target (no sudo, not in `docker` or `admin`), which `scripts/setup-ssh-target.sh` creates on Linux and macOS, and keep any key that can become root out of the mount: see [Privileged SSH](#privileged-ssh-devbox-ssh-elevated).

For Kubernetes, create a Secret separately and mount its kubeconfig at `$HOME/.kube/config` using an overlay. Do not commit the credential contents. A target role typically needs pod listing, `pods/exec`, and only the namespace(s) you intend to manage.

## Hooks and bootstrap

The container image installs managed agent hooks without changing mounted user config. Remote bootstrap uses user hook configuration and makes a `.pre-devbox` backup of existing JSON settings. If `~/.claude/settings.json` or `~/.codex/hooks.json` (or the `~/.claude` or `~/.codex` directory) is a symlink, bootstrap and startup leave it alone: no hooks, no `remoteControlAtStartup`, no `.pre-devbox` copy next to the link. Bootstrap prints `Skipped: ...` and `devbox doctor` reports `agent_settings.<agent>.state: managed-link` with `hooks: false` and a hint. Add the entries to the file the link points at (see the README's dotfiles section). `devbox doctor` also shows `hooks` and `remote_control` for every target. Review Codex user hooks through `/hooks`; bootstrap does not bypass trust review or approval policies.

Bootstrap is explicit and repeatable. It checks Python/Zellij first, replaces the helper bundle, replaces only hooks whose command invokes devbox-status, and preserves unrelated settings. A settings file whose content would not change is not rewritten, so a second bootstrap leaves it untouched. Remote targets require Python 3.10 or newer. The hooks and the MCP server run the absolute `python3` bootstrap found on the environment's `path`, so agents started outside devbox on the target (where `python3` may be older) still run them.

On a target, `claude_remote_control` and `claude_in_chrome` (`true` or `false`) on an environment in `environments.yaml` override `DEVBOX_CLAUDE_REMOTE_CONTROL` and `DEVBOX_CLAUDE_IN_CHROME` for that environment's bootstrap. Either way, bootstrap only sets the preference when the user hasn't chosen a value.

To undo bootstrap on a target, run `python3 ~/.local/share/devbox/bootstrap.py --remove` there. It removes devbox's hook groups, the `devbox` MCP server (Claude and Codex), the `devbox@devbox` plugin and marketplace, and devbox's skill links. It keeps `remoteControlAtStartup` and the Claude in Chrome keys, which then read like your own choice. The `.pre-devbox` files hold each file as it was before the first bootstrap.

The helper reports its release version and a protocol number when devbox connects. If the version differs from devbox's own, devbox logs a warning and connects anyway. With `auto_bootstrap: true` on the environment in `environments.yaml` (default `false`), devbox instead re-runs bootstrap once before attaching, so upgrading or rolling back devbox needs no manual step; since bootstrap writes agent hook settings into the target's home, enable it only for targets you are happy to have devbox update. A helper whose protocol is the current one or the one before it is accepted. An older one is refused with an error that names the supported protocols; run `devbox env bootstrap <target>` to update it.

Additions that keep the protocol are announced in the same reply as a list of features, so devbox and its targets can be upgraded separately in either order. An older devbox ignores the list. A newer one uses only the features the helper names, and shows sessions on an older helper without the newer detail. With the `typing` feature, the snapshot request carries the gateway's user-typing lease (holder and seconds left), which the helper stores so its message nudges wait. With the `prompts` and `branch` features, the helper's once-a-second status snapshot carries each agent's pending prompt and the session's branch. The snapshot only reads files the agent hooks already wrote, and takes the branch from the checkout's `.git/HEAD`, which it reads again only when the file changes. It never starts `git` or any other process on the target. With the `usage` feature the snapshot also carries a Claude session's token usage (see [usage.md](usage.md)). With the `hook-state` feature, the gateway mirrors the session's hand-off status, Needs-me items, newest journal time and resolved `[hooks]` settings to the helper (once a second, only when changed), so the status hooks inject the same state and notices as on a local session. Without it, a remote session's hooks show no state. With the `bao-token` feature, the dashboard's OpenBao login writes its token into the target's home (see below).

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
| `session_kill` | `devbox kill`, limited to your own descendants and yourself |
| `widget_get`, `widget_patch` | `devbox widget get`, `patch` |
| `needs_add`, `needs_list`, `needs_done` | `devbox needs add`, `list`, `done` / `dismiss` |
| `journal_add`, `journal_list` | `devbox journal add`, `list` |
| `handoff_write`, `handoff_show` | `devbox handoff write`, `show` |
| `ci_wait` | `devbox wait-ci` (`action`: `add`, `list` or `cancel`) |

Delegated-control tools are not exposed yet.

## Session widget state

Sidebar widgets keep their records in one store, so the dashboard, agents and scripts read and write the same data. `app/devbox/messaging/widgets.py` declares each widget in `REGISTRY` with a shape, its fields and what happens to it when the session ends:

| Widget | Shape | Holds |
|---|---|---|
| `needs` | items | what only the user can do, check or decide: `text`, `kind` (do, check, decide), `state` (open, done, dismissed), `key`, `link`, `command`, `note`; `done_at` is set when it leaves `open` |
| `todo` | items | the agent's own plan: `text`, `state` (pending, in_progress, done, blocked), `note` (why it is blocked). Written with `devbox todo` or the `todo_*` MCP tools |
| `journal` | log | what happened: `type` (note, command, link, pr, fix, decision, release, handoff, plan, progress, blocker, question), `text`, `link`, `command`, `output`, `pr`, `state` (a PR's lifecycle), `problem`, `why`, `tags` |
| `status` | items | the hand-off status block: one item `status` with `goal` (up to 1000 characters), `state` and `next` (up to 3000 each) |
| `board` | items | a work manager's board: `kind` (effort, dep), `effort` and `uid` (the PM), and for a dep `on`, `on_uid` (the PM it waits on) and `note` |
| `notes` | text | the session's `notes.md`; `devbox-notes` and the Notes widget are unchanged |

An **items** widget is `sessions/<name>/widgets/<widget>.json`: a list of items, each with an `id`, a version `v`, `added_by`, `updated_by` (`{session, pane, uid}`, or `{session: "user"}` for the dashboard) and timestamps. A **log** widget is append-only `widgets/<widget>.jsonl`, rotated at 1 MiB like the event log; an edit or removal is appended as a record that names the entry, and reads fold it in. Every widget has a `rev` that moves on each write, so a poller can compare one number. For remote sessions the records live on the gateway, like notes; a remote agent reaches them through the relay.

A patch is a list of ops, applied all or none:

- `{op: add, fields, id?, before?}` (an omitted id is generated, such as `n7`)
- `{op: update, id, base_v?, fields}` and `{op: remove, id, base_v?}`
- `{op: move, id, before?}` (no `before` moves it to the end; a move does not change versions)
- notes take `{op: append, text}`

With `base_v`, an op fails with a conflict only when that same item changed or was removed meanwhile, so a tick in the dashboard and an agent adding an item at the same time both succeed. A whole-list replace (`PUT`, `devbox widget set`) takes `base_rev` and fails if anything changed.

HTTP (`/api/sessions/<name>/...`): `GET widgets` lists the widgets with their fields and revs; `GET widgets/<w>[?type=&limit=&scope=]` reads one; `PATCH widgets/<w>` takes `{ops}`; `PUT widgets/<w>` takes `{items, base_rev}` (or `{content, base_version}` for notes). A conflict is `409` with the current item (`{id, item}`) or document (`{rev, items}`). Dashboard writes are recorded as the user. On the control socket these routes are read-only: an agent writes with `devbox widget`, which checks the caller, and a `PUT` or `PATCH` there is `403`.

`type` takes one log type or several separated by commas. `scope=subtree` (`devbox widget get --subtree`) reads the session and every live descendant, ten levels down, as one list: each item carries `session` and `depth`, and `revs` holds each session's rev. A log's entries are merged oldest first and `limit` applies to the merged list. `notes` has no subtree view.

When someone other than an item's adder updates or removes a `needs` item, and the adder's session still runs (the same session, by its uid, not a later one with the same name), the adder's pane gets a devbox message of kind `update` from the writer (the user for a dashboard tick). One write sends each adder one message listing its items. A write that changes nothing sends none. The messages go out after the write returns, and one that cannot be delivered is logged.

When a session is killed, each widget's `on_end` runs just before its folder is archived. `needs` is `hand_up`: its open items move to the nearest live ancestor under new ids (even past the 500-item limit, so none is lost), each with `handed_from: {session, uid, id, at}`, and the ancestor's journal gets one `handoff` entry naming the archive folder. The other widgets are `archive`: their records stay in the archived folder.

The PM tree (`GET .../tree`, the tree stream) gives each node `needs_open`, `todo: {done, total}`, `blockers` (todo items in state `blocked`) and `widget_revs`. A sidebar widget gets `ctx.watchWidget(name, cb)`: one shared poll of `GET widgets` about every 1.5 seconds while the tab is visible calls `cb(rev)` with the current rev and on each change, and the returned function stops watching. The poll stops when nothing watches, and a widget's watches stop when it unmounts (see [Widgets](design/ui.md#widgets)).

`devbox widget list|get|set|patch [WIDGET] [--session NAME]` and the MCP tools run as the detected session, over the control socket or the remote relay. `--session` names whose widget it is: an agent may use its own session's widgets and its descendants', and anything else is refused (`403`). Examples:

```sh
devbox widget patch needs --add --set text='Put the ESPN key in OpenBao' --set kind=do --set key=bao:fantasy/espn-key
devbox widget patch needs --update n3 --base-v 2 --set state=done --session ui-369
devbox widget get journal --type decision --limit 20
devbox widget get needs --subtree
echo '[{"op": "move", "id": "t4", "before": "t1"}]' | devbox widget patch todo -
```

### Needs me

`devbox needs` (and the MCP tools `needs_add`, `needs_list`, `needs_done`) is the user's to-do list over the `needs` widget; the devbox-needs skill tells agents when to use it. It runs as a few `widget` operations, so it works the same over the relay.

```sh
devbox needs add "Check the Needs-me tab at phone width" --kind check --link https://devbox.local/view/pm-ui
devbox needs add "Put the ESPN key in OpenBao" --key bao:fantasy/espn-key
devbox needs list [--scope subtree] [--all] [--json]
devbox needs done ID [--note TEXT]     # or dismiss
devbox needs merge ID ID... [--key KEY]
```

An item is named by its id (your own session's) or `SESSION/ID` (a descendant's; `list --scope subtree` prints them that way). Items that share a `key` are one thing to do: `done` or `dismiss` on one closes every open item with that key in the caller's subtree, and each adder gets its `update` message. `merge` gives items one key: the `--key` given, else one they already have, else `merge:SESSION/ID` of the first.

In the dashboard, **Needs me** is the first sidebar widget: the session's open items with checkboxes, a link that opens in a new tab and a copyable command; done items fold under "N done"; the user adds items, and with Edit changes, reorders (↑ ↓) or dismisses them. A tick sends only the new state, so it never conflicts with an agent's write; an edit names the item's version and reloads on a conflict. A session card shows "Needs me: N" for its own and its descendants' open items, and a PM's rail shows each child's count. The PM workspace's **Needs me** entry (and the phone tab of that name) shows the subtree's prompts, then its items: rows that share a key show as one (×N) and one tick closes them all, and **Merge…** gives two rows one key. The PM's default view is still its own terminal.

### Journal and hand-off

`devbox journal` (and the MCP tools `journal_add`, `journal_list`) writes and reads the session's `journal`; the devbox-journal skill tells agents which type to use. `devbox handoff` (and `handoff_write`, `handoff_show`) writes and reads the `status` block; the devbox-handoff skill and the **Hand off** button use it.

```sh
devbox journal add --type fix "Item-level PATCH" --problem "Ticks raced the add" --pr 412
devbox journal add --type decision "Append-only edits" --why "one writer per line"
devbox journal add --type command --command "node --test app/tests" --output - < out.txt
devbox journal list [--type A,B|agent] [--since 2h] [--author agent|user|auto|SESSION] [--scope session|curated|subtree] [--limit N] [--json]
devbox handoff write --goal TEXT --state TEXT --next TEXT    # - reads stdin
devbox handoff show [--json]
```

A bare `--pr N` names PR N in the current checkout's GitHub repository (`OWNER/REPO#N`). `--type agent` is the agent log: `plan`, `progress`, `blocker`, `question` and `handoff`. `--author` matches the entry's writer: `user` (the dashboard), `auto` (devbox itself) or `agent` (any session), or one session by name. `--scope curated` is what an ancestor sees by default: its own entries plus its descendants' `decision`, `pr`, `release`, `fix`, `blocker` and `handoff` entries, named `SESSION/ID`; `subtree` adds every descendant entry.

devbox keeps one `pr` entry per PR on the owning session's journal: on each pass the PR watcher adds it if it is missing and updates its `state` as the PR moves through review to `merged` or `closed`, writing only when something changed. Adding a `pr` entry for a PR the journal already has updates that entry instead, whichever writer came first, so each PR shows once; a `fix` or `decision` can still name the same PR. Raw PR events, which only a lifecycle change logs, stay in the event log.

`devbox handoff write` replaces the status block and adds one `handoff` journal entry with a snapshot of it and the number of open Needs-me items; it needs at least one of goal, state and next, and a field over its limit is refused before anything is written. `devbox handoff show` prints the status block, the open Needs-me items and the newest decision, fix, PR, release, blocker, question and hand-off entries: what a new context reads after `/clear`.

### Work-manager board

`devbox board` (and the MCP tools `board_show`, `board_order`, `board_dep`) is a work manager's board: its efforts (each child session but scratch shells, usually one PM per effort) in the user's priority order, generated from records. The devbox-work-manager skill tells agents how to use it.

```sh
devbox board show [--json]
devbox board order PM [PM...]                       # these first, in this order; the rest keep theirs
devbox board dep add PM --on OTHER [--note TEXT]    # PM waits on OTHER; adding it again replaces the note
devbox board dep rm PM --on OTHER
```

Each effort shows its PM's state, its Needs-me count (the open items and pending prompts of the PM and its whole subtree), its status block (`devbox handoff write`), its workers (two levels below the PM) with todo progress, blocked todos and PRs, and the efforts it waits on. A decision list follows: the whole subtree's open `decide` items and pending prompts (scratch shells left out, as `devbox needs` leaves them out), one group per effort in priority order and then "across efforts" (the work manager's own). Items that share a key are one row, under the highest-priority effort among them, and an open do or check item with a decision's key joins its row, so one tick closes them all as in Needs me.

Only the order and the dependencies are stored, in the work manager's `board` widget: one `effort` item per ordered PM (the list order is the priority order) and one `dep` item per dependency. Efforts not ordered yet follow the ordered ones, by name. Items name a PM by its uid as well as its name, so a later session that takes an ended PM's name does not inherit its place. An entry whose PM no live session holds any more shows as ended, and the next `order` or `dep` drops it; a PM that is live but briefly not a child (detached and re-adopted) keeps its entries. Reading the board takes no session lock, so it never recreates the folder of a PM that is being killed. Writes replace the list with the `base_rev` that was read, so a concurrent change refuses the write instead of losing it. `show` reads through the `board` operation, so it works the same over the relay.

In the dashboard, a work manager's PM workspace (a session with grandchildren, or whose board was ever written) gets a **Board** row at the top of the rail. It shows the same board, read through the `board` operation (`POST /api/sessions/<wm>/board`) and read again whenever the tree stream changes something on it. Efforts sit in columns, each with its PM's card, status block, workers and what it waits on, beside the decision list. **Move up** and **Move down** on an effort write the whole order as the user (`PUT …/widgets/board` with `base_rev`; a concurrent change is a 409, and the board reloads). Ticking a decision closes it like a tick in Needs me, and every adder is told. Clicking a worker, a PM or a prompt opens that session. Dependencies show as **Waits on** lines and are edited from the CLI or MCP. On a phone, Board takes the Children tab's place: efforts stack, each PM's workers fold into one line, and a **Board | Decide** switch shows the efforts or the decisions.

Devbox registers the server as `devbox` in the user's `~/.claude.json` (`mcpServers`) and `~/.codex/config.toml` (`[mcp_servers.devbox]`), at home setup and on remote bootstrap. Other servers are never touched, and an existing `devbox` entry is kept. Managed MCP config is not used, because Claude treats it as the only MCP source.

Worktrees made by `devbox spawn --worktree` inherit Claude's folder trust: when the repo is already trusted in `~/.claude.json` (`projects[<path>].hasTrustDialogAccepted`), the new worktree is marked trusted so the child skips the trust dialog. Untrusted repos still prompt, and a missing, unparsable or symlinked `~/.claude.json` is left alone.

## Message urgency

Which `devbox-msg` kinds interrupt the receiver is configurable. An urgent message blocks the receiver's `Stop` until it has seen the message, and an idle agent gets a typed pointer line. Other messages wait for the receiver's next prompt. Urgency is resolved when the message is delivered, and the first match wins:

1. The message flag: `devbox msg send ... --urgent` or `--quiet`.
2. The recipient session's setting, kept in its meta as `messages: {"nudge": [kinds], "quiet": [kinds]}`. Set it with `devbox msg config SESSION --nudge done,update --quiet github` (`--reset` clears it), or `PATCH /api/sessions/{name}/meta`. `quiet` beats `nudge`.
3. The user config file, `$DEVBOX_CONFIG` or `~/.config/devbox/config.toml`, read by the devbox server:

   ```toml
   [messages]
   nudge = ["question", "blocker", "contract", "review", "github", "done"]  # replaces the default set
   nudge_after = 30    # seconds an urgent message waits before the nudge
   batch_window = 10   # wait this long after the newest message so a burst gets one line
   waiting_after = 300 # seconds a child may wait on a prompt, with nobody typing in it, before the PM is woken
   ```

   A missing or invalid file means the defaults.

   The same file sets the spawn limit, re-read on change so no restart is needed; Settings › Agents edits it too (`spawn.limit`). `DEVBOX_SPAWN_LIMIT` wins when set; a value that is not a whole number of 0 or more is ignored:

   ```toml
   [spawn]
   limit = 10   # live children per parent; 0 = no limit
   ```

   A `local.toml` in the same directory (untracked, for this machine only) is read over it: a key set in both takes the `local.toml` value, and tables merge key by key. A missing or invalid `local.toml` changes nothing. This applies to every table of the user config, not only `[messages]`. Environment variables still win over both files.
4. The defaults: `question`, `blocker`, `contract`, `review` and `github` are urgent. `update` and `done` are not, except that a session which has spawned children (a PM) also nudges on `done`.

A message gets one pointer line per pane per batch, never one per message. An idle PM wakes within `nudge_after` + `batch_window` of a child's `done`. On a managed target the server resolves each message's urgency and the target stores it, but `nudge_after` and `batch_window` use the defaults there. The server also copies the session's `meta.json` (parent link, title, message settings) to the target when it connects, when it spawns a child and after every change, so the target's own copy matches the server's. If typing a nudge fails (no focusable pane, `zellij` unavailable), the message is nudged again after 30 seconds.


## Jira work items

A session's work item can be a Jira issue as well as a GitHub issue. Jira is off until the user config (`$DEVBOX_CONFIG` or `~/.config/devbox/config.toml`, with `local.toml` over it) has a base URL; without it nothing below changes and no Jira call is made:

```toml
[jira]
base_url = "https://example.atlassian.net"   # links are <base_url>/browse/<KEY>
email = "you@example.com"                    # the Atlassian account the API token belongs to
# token_file = "~/.config/devbox/jira-token" # default: jira-token next to the config file
# api_url = "https://api.atlassian.com/ex/jira/<cloudId>"  # for a scoped token; default base_url
```

`base_url` is also the `jira.base_url` setting on the Settings page. Without it a Jira key shows as text; with it the key links to the issue.

Put an Atlassian API token, and nothing else, in the token file (`chmod 600`). `DEVBOX_JIRA_TOKEN_FILE` overrides its path.

- `devbox spawn --issue ACME-123` stores a Jira item (it works without the config too; the link appears once `base_url` is set).
- Otherwise a key like `ACME-123` is read from the PR title, then from the branch (`feat/ACME-123-foo`, `ACME-123-foo`). A GitHub closing reference in the PR, or a GitHub issue number at the start of the branch, still wins.
- Titles, states and issue links come from a read-only lookup, `GET <api_url>/rest/api/3/issue/<KEY>?fields=summary,status,issuelinks`, made on the PR watcher's once-a-minute cycle and cached for 5 minutes. Building the session tree never calls Jira, so a slow or unreachable Jira only leaves titles blank. A missing token, a refused login (401/403), an unknown key (404) or a network error is logged once and otherwise ignored; the token is never logged.

## Title, work item and PRs

Each session has a title (80 characters), a work item and a list of PRs that may span repos. The cards and the PM rail show the work item and one row per PR with its live state.

- `devbox spawn --issue ACME-123` sets the work item at the start; `devbox session set [--title T] [--issue REF] [--pr OWNER/REPO#N]... [--remove-pr OWNER/REPO#N]...` changes them later (`--issue ""` clears the work item). Agents can use the `session_set` MCP tool (`title`, `issue`, `add_pr`, `remove_pr`). The session page's Work widget edits the same fields through `POST /api/sessions/<name>/work`, which takes the `session set` fields and sends only what changed.
- The PR watcher tracks every PR it matches to the session (view URL in the body, or the checked-out branch) plus every PR in the session's `prs` list, whichever repo or author. A listed PR is shown only: the watcher sends no messages for it and never merges it.

## CI waits (`devbox wait-ci`)

An agent hands a CI wait to devbox instead of running `gh pr checks --watch`, a sleep loop or a monitor: `devbox wait-ci [PR]` (MCP `ci_wait`) stores the wait in `<state>/ci-waits.json`, returns at once, and the agent ends its turn. PR is `OWNER/REPO#N`, a PR URL or a number in the repository of the session's own PR; without one it is the session's PR (the one the watcher matched, else the last in its `prs` list). `--timeout DUR` (default `2h`, at most `24h`, at least a second), `--list` and `--cancel [PR]` (a cancel from a pane cancels only that pane's waits). A wait belongs to the calling pane, so two agents of one session can each wait on the same PR, and to the session's UID, so a later session that reuses the name never inherits it.

While any wait is pending, the runtime polls the waited PRs and commits every 15 seconds, at most four fetches at a time, in a background task that never overlaps itself and is cut off after two minutes, so a slow GitHub never holds up the sessions (the full watcher pass stays at once a minute). Each wait ends with one `github` message to its pane, always urgent (whatever the session or `[messages]` settings say about `github`), so an idle agent gets the usual nudge line:

- `CI passed on o/r#12 at abc1234: 6 checks (URL)` once every check of the head commit completed, none failed and the commit's overall rollup is not pending.
- `CI failed on o/r#12 at abc1234: test (2 still running) (URL)` as soon as one check fails (including `ACTION_REQUIRED` and `STALE`), without waiting for the slower ones, or when the rollup failed on a check past the first 50 the query lists. The first three failed GitHub Actions jobs follow with their links and log tails, read server-side from the job's own log (`gh api repos/o/r/actions/jobs/N/logs`), which exists once the job finished even while the rest of its run goes on: the lines up to the first `##[error]`, at most 12 lines or 800 characters each.
- `Stopped waiting for CI on o/r#12 after 2h with build still running (URL)` when the timeout passes; `No checks reported on o/r#12 …` when the head commit still has no checks five minutes after the wait began; `o/r#12 was merged; stopped waiting for its CI` or `… was closed …`; `GitHub has no PR o/r#12 that devbox can read …` at once when GitHub says the PR or repository does not exist (other read errors are retried until the timeout).

A push while waiting moves the wait to the new head commit. A message that cannot be delivered keeps the wait, and is tried again on each poll until an hour past its deadline. A cancel or a restart of the wait while a poll is fetching wins over that poll. While a session waits on its own PR, the watcher's `Failed checks` blocker holds back the new failures, since the wait reports them; once the wait has reported them to the PR's owner they are not repeated, and if the wait is cancelled first the blocker sends them. A wait on another session's PR leaves the owner's blocker alone. Waits of ended sessions are dropped. Reviews and merges keep arriving as before, with or without a wait.

A wait can also name a commit outside any PR: `devbox wait-ci OWNER/REPO@REV`, where REV is a SHA, a branch or a tag. Use it for the build on `main` after a merge or a release tag's workflows. The first poll pins the wait to the commit REV names then, so a later push to the branch does not move it. For the merge commit itself, give its SHA: `devbox wait-ci o/r@$(gh pr view 12 --json mergeCommit -q .mergeCommit.oid)`. The messages are the same, with the commit's page as the link (`CI passed on o/r@main at abc1234: 3 checks (https://github.com/o/r/commit/…)`). A REV that GitHub cannot resolve is retried until the timeout.

## The PM digest

A PM hears about its children from devbox code instead of running `gh` or reading every child's inbox. The PR watcher, the status hub and the runtime write these events to the PM's event log (`devbox events`):

- `pr`: a child's PR changed lifecycle state (`draft`, `ready`, `checks_failed`, `changes_requested`, `approved`, `merge_ready`, `merged`, `closed`). PRs that were already open when the server started, or state written before lifecycles were tracked, seed silently.
- `prompt`: a child's prompt opened or ended.
- `child_ended` and `membership`.

Every few seconds the server sends each PM one `update` message from `devbox` that covers everything since the last one, batched by the same `nudge_after` and `batch_window` as nudges, for example `billing-api: acme/billing#41 checks failed · billing-docs: acme/billing#43 merged · billing-ui is waiting on a plan approval`. A prompt's ending names the option the user chose ("the user answered a permission prompt (Yes)", "the user approved the plan") or says it was cleared in the terminal. Text the user typed is never repeated. A child that is waiting on a prompt and has an unread message in the PM's inbox is listed with both. A child's prompt events fold into one line (`billing-api: 4 questions answered, now waiting on a question`). A digest with a merge, failed checks, a prompt that is still pending after `waiting_after` seconds with nobody typing in that child, or a child that ended without a `done` message and was not ended by the PM is sent urgent, so it wakes the PM. A prompt younger than that holds the digest back until it is answered or old enough, and one the user is typing into is reported without waking the PM; prompts answered in the terminal and children the PM ended itself are reported without waking it. Other digests follow the `update` urgency rules above. A merge is no longer also sent to the parent as a `done` message; the child still gets its `github` merged message. The digest cursor is `sessions/<pm>/digest.json`; a PM without one starts from the server's start, so older history is never replayed. A PM whose last child ended keeps its digest.

`devbox prompts [--child NAME]` (MCP `session_prompts`) returns the pending prompt records of the caller's descendants, keyed by child, over the control socket and the remote relay. Answering stays a dashboard user action, with one opt-in exception: while `pm.approve_child_plans` is on (Settings › Agents, `DEVBOX_PM_APPROVE_CHILD_PLANS`, off by default), `devbox prompts answer CHILD PROMPT_ID --choice yes_auto|yes_manual|feedback [--text ...]` (MCP `session_prompt_answer`) lets a session answer a descendant's **plan** prompt on the user's behalf, so children can start in plan mode and still run unattended. The gateway checks the setting, that CHILD is a descendant and that the prompt is a pending plan, on every path; otherwise it answers 403. Permission, question, trust and idle-input prompts stay the user's. The answer goes through the same claim and screen check as the dashboard's, and is recorded as a `user_action` with `actor` set to the PM and `via: delegated` in both sessions' logs, plus a `plan` journal entry in the child with the plan text and who answered it. The PM's digest names the PM, not the user, as the one who approved.

Children are told to open PRs as drafts, mark them ready when they are done from their side, and hand CI waits to `devbox wait-ci` (the line spawn appends to the prompt). Setting `spawn.pr_flow` (`DEVBOX_SPAWN_PR_FLOW`) chooses the wording: `ready_when_done` (default) or `ready_when_green`, which also waits for passing checks and says so, for repositories where Copilot review waits for ready PRs.

### Merge policy

Each PM has a merge policy for its **direct** children's PRs, kept as `merge_policy` in its `meta.json`:

- `off` (the default): devbox never merges.
- `auto-merge`: once a PR is out of draft, the PR watcher runs `gh pr merge --auto` with the repository's default merge method, so GitHub merges it when its requirements pass.
- `merge-when-ready`: the watcher runs `gh pr merge` with the repository's default method once the PR is `merge_ready` (ready, checks green, approved or no review required, mergeable).

The policy is set only from the PM page's **Merge** menu (`POST /api/sessions/{pm}/merge-policy {"policy": …}`), a user action: it is refused over the control socket, the remote relay and MCP, honours `DEVBOX_USER_ACTIONS=access-only`, and is audited as a `user_action` (`action: merge_policy`) in the PM's log. `PATCH …/meta` refuses the field. The merge message is always explicit: the subject is `<PR title> (#N)` and the body is the PR body with attribution trailers (`Co-Authored-By:`, `Claude-Session:`, the `🤖 Generated with` footer and session links) removed, so GitHub never builds one from the branch's commits. Without a known default method it squashes; a repository whose default is rebase gets `--rebase`, which carries no message. Merges run with the server's own `gh` auth, so branch protection, required reviews and merge queues still apply. Each head commit gets one try: a refused merge is logged as a `pr_merge` event (`result: refused`, the first line of gh's error) and reported in the digest, and it is tried again only after a new push or a policy change. A successful merge then takes the usual merged path: the child's `github` message starts post-merge.

## Spawning child sessions

`devbox spawn [--name N] [--environment E] [--cwd DIR | --worktree BRANCH] [--agent claude|codex] [--model M] [--effort LEVEL] [--permission-mode plan|auto] [--prompt TEXT|-]` creates a session, optionally a git worktree beside the current repository, starts the agent with the prompt, and prints the child's name and URL. `--effort` is checked against a per-agent list (claude `--effort low|medium|high|xhigh|max`; codex `-c model_reasoning_effort=minimal|low|medium|high|xhigh`), is recorded in `spawn.json` and `resume.json`, and is passed again when a restart resumes the conversation; unset adds no flag. The child's `meta.json` records `parent: <session>[:<pane>]` from the detected session (never from an argument), and the dashboard API returns it as `parent`. The prompt gets one line naming the parent and how to message it. It works for local and managed environments; a worktree needs the child in the caller's own environment. The `devbox-spawn` skill covers when to spawn and how to brief a child. Spawn works at any depth, so a work manager can run PMs that run their own workers; the `devbox-work-manager` skill covers that layout.

`devbox kill NAME... [--self] [--children] [--yes]` ends sessions through the control socket (the runtime's `kill`: zellij `delete-session`, disconnect, archive the session directory). The server refuses the calling session without `--self` and unknown sessions; `--children` ends only the caller's children that are done or idle with no unread urgent messages, listing them and asking unless `--yes`. `--self` replies first, then ends the session. Exit code 0 only if every named session was ended. Over the control socket and the remote relay the server always limits targets to the caller itself (with `--self`) and its descendants (children, and their children); ending an unrelated session is a user action through the dashboard's authenticated HTTP API. This is a guard against mistakes and confused agents, not a security boundary: the in-pod access token (`<state>/access-token`, used by dotfiles' `devbox-pm`) still grants full API access.

## PM workspace

A session page with child sessions gets a **workspace rail** on its left: every child with a live state, its branch, PR and unread count, the pending prompt count for the whole subtree, and a pane for the selected child. Sessions without children look as before, and `?workspace=1` shows the rail for a session that has none yet. Grandchildren are collapsed under their parent with an aggregate ("1 waiting, 2 working") and expand in place.

- The rail follows the session's tree stream (`GET /api/sessions/NAME/tree/events`), one server-sent-events connection per open page. Browsers allow about six HTTP/1.1 connections per host, so several workspace pages plus their terminals can reach that limit over plain HTTP/1.1; over HTTP/2 the streams share one connection.
- The selected child's terminal is shown **read-only** under its header. It is a second `ttyd` for that child, started when the page asks for it (`POST /api/sessions/NAME/peek`, dashboard-only) on loopback ports 7790-7889, behind the `/ro/<slot>/` proxy path, and stopped 30 seconds after the page stops renewing it. Zellij sizes a session to its smallest client, so the preview and a full terminal never run together: opening the child's full terminal (in any tab) closes the preview, and the preview stays paused until it is closed. Only the selected child's terminal is connected; **Hide terminal** collapses it and is remembered per browser. Pending prompts show as read-only cards; answer them in the terminal.
- **Open full terminal** goes to the child's own page with a "Back to PARENT" chip that returns with the same child selected (`?child=` and `?from=` in the URL).
- The selected child's terminal is live: a click or a tap goes straight into it. A key or a tap there takes the page's user-typing lease through `POST /api/sessions/NAME/typing` (dashboard-only, `{holder}` per tab). It is renewed at most every 5 s while keys keep coming and released through `/typing/release` after 10 s without a key or when the terminal loses focus, and it lapses after 15 s if the page goes away. Any number of tabs may hold it. While anyone does, the child's tree node shows `typing: true` and `typing_by`, the header shows a "⌨ typing" chip, other tabs pause its prompt buttons, answers return `423 busy` and message nudges to it wait. Each new lease is recorded as a `user_action` event (`action: terminal_input`) in the child's and the PM's logs; keystrokes are not. The lease is held in the gateway's store and mirrored to a remote target's helper with each status snapshot (the `typing` feature), so the helper's nudges wait too. A helper without the feature, or a gateway that is cut off, can nudge for at most the 15 s the lease has left.
- **+ New child…** opens the spawn form (name, agent, model, permission mode, worktree branch or directory, prompt) with this session as the parent. It calls `POST /api/spawn` with `parent`, which only the dashboard may do (agents use `devbox spawn`); the spawn limit applies, and the action is recorded as a `user_action` event in the parent's and the child's logs (`devbox events --type user_action`).
- **Adopt…** and **Detach** change membership from the PM page, and **Adopt…**/**Move…** on a dashboard card does the same from the other side. They are user actions (`POST /api/sessions/{s}/adopt` and `/detach`; agents get 403) that log a `membership` event in both sessions. Agents use `devbox adopt --parent PM` (the caller joins a PM), `devbox adopt CHILD` (a PM asks the user, who accepts or declines a card on its page; requests live in gateway memory and are dropped on restart) and `devbox detach [CHILD]`. Cycles, self-adopt, shells and the spawn limit are refused. `meta.json` also holds `uid` and `parent_uid`: a link counts only while the parent's uid matches, so when a PM ends its live children move to its nearest live ancestor (a `membership` event with `action=reparented`, `from` and `to`; the spawn limit never refuses it), and only with no live ancestor do they show "parent ended" (`parent_gone` in the API) and a new session reusing its name does not inherit them; `devbox msg send --to parent` then explains that the parent has ended. On upgrade, a link with no `parent_uid` is stamped if its parent is running, otherwise marked gone.
- **+ Shell** (`POST /api/sessions/NAME/shell`, dashboard-only) starts a plain terminal in the session's environment and working directory, named `NAME-sh<n>`, with `kind: shell` and `parent: NAME` in its `meta.json`. It opens as a main-area view and is listed under Shells. A shell is not a child: nudges, messages to `children`, `devbox wait`/`kill --children` and the spawn limit ignore it. It ends when its session is killed (the dashboard's kill confirmation lists it) and, like any session, comes back after a server restart without its scrollback.
- **Browser** is a main-area view of the shared browser. A child that opens a page there gets a 🌐 marker in the rail, and the Browser entry shows a dot until it is opened. Links an agent asks this browser to open are listed in that child's pane with the same claim-once behaviour as the sidebar's list.
- The dashboard groups sessions by parent by default (**Group by** > Parent session), shows a child count and aggregate state on a PM's card, and marks a child whose parent has ended.

## Loopback OIDC logins (`devbox auth-relay`)

CLIs such as `bao login -method=oidc` wait for the browser's redirect on `localhost:8250` inside the session, which a Mac or phone browser can't reach. With `DEVBOX_PUBLIC_URL` set, devbox serves the callback itself at `GET <DEVBOX_PUBLIC_URL>/oidc/callback`, behind the same auth as the rest of the app, and replays it to the session's loopback port:

```bash
devbox auth-relay --port 8250 -- bao login -method=oidc \
  callbackmethod=https callbackhost=devbox.example.com callbackport=443 skip_browser=true
```

The command prints an authorization URL. `auth-relay` registers its `state` with devbox for 5 minutes, then opens the URL in the viewer's browser (`devbox-open --target local`) and waits for the command to exit. When the browser lands on the callback, devbox looks up `state`, makes one `GET /oidc/callback?...` to `127.0.0.1:<registered port>` in that session's environment (through the forward for SSH/Kubernetes targets) and shows "Signed in, you can close this tab".

- `bao` always builds the redirect URI as `<callbackmethod>://<callbackhost>:<callbackport>/oidc/callback`, so the OpenBao OIDC role and the Google OAuth client must allow `https://<public host>:443/oidc/callback`. The path can't be changed.
- Registration is refused unless the URL's `redirect_uri` is this devbox's callback, and for ports below 1024 or ports devbox itself uses. Unknown, expired and already-used `state` values get a 4xx and nothing is replayed.
- With no `DEVBOX_PUBLIC_URL`, `auth-relay` reports why it can't relay and the command keeps running, so the callback URL can still be pasted back by hand.
- `gh auth login --web` needs none of this: it uses the device-code flow.

## Secrets (OpenBao or Vault)

devbox talks to [OpenBao](https://openbao.org) or HashiCorp Vault (self-hosted, Enterprise or HCP) for the [dashboard login](#openbao-login-from-the-dashboard) and [elevated access](#elevated-openbao-access-devbox-bao-elevate). Both servers speak the same HTTP API, and devbox only uses that API, so the choice changes labels, defaults and the CLI the doctor checks. Set it under `[secrets]` in `config.toml`, or on the [Settings page](#settings-page):

```toml
[secrets]
provider = "vault"                          # or "openbao" (the default)
addr = "https://vault.example.com:8200"     # unset with provider = "vault": VAULT_ADDR
namespace = "admin/team-a"                  # Vault Enterprise / HCP; unset: VAULT_NAMESPACE, else BAO_NAMESPACE
oidc_role = "devbox"                        # default admin
oidc_mount = "oidc"                         # auth/<mount>
k8s_role = "devbox"                         # bao-elevate's kubernetes auth role
```

- **Older names.** `DEVBOX_BAO_ADDR`, `DEVBOX_BAO_ROLE`, `DEVBOX_BAO_MOUNT` and `DEVBOX_BAO_K8S_ROLE` keep working as aliases of the `DEVBOX_SECRETS_*` variables, so an existing OpenBao install needs no change. `VAULT_ADDR` counts only with `provider = "vault"`, so an OpenBao gateway that happens to have it set never gains a login button.
- **Namespaces.** With `namespace` set, every call devbox makes sends `X-Vault-Namespace`: the OIDC login, the token status, elevation and the `ssh-elevated` KV read. Sessions get `VAULT_NAMESPACE` and `BAO_NAMESPACE`. OpenBao 2.x has namespaces too; the setting works the same with either provider. Leave it empty on Vault Community and on HCP's root namespace.
- **The OIDC role.** Set it up on Vault exactly as on OpenBao: an OIDC auth mount (`vault auth enable oidc`), a role whose `allowed_redirect_uris` includes `<DEVBOX_PUBLIC_URL>/oidc/callback` (and the `:443` form), and the same URI on the IdP's OAuth client. In a namespace, create the mount and role inside it (`vault auth enable -namespace=admin/team-a oidc`).
- **Sessions.** Every session gets `BAO_ADDR` and `VAULT_ADDR` set to the same address, from the gateway's own `BAO_ADDR` or `VAULT_ADDR` when one is set, else `secrets.addr`. A value already in the gateway's environment is never replaced. The token the dashboard stores in `~/.vault-token` is read by both CLIs.
- **The CLI.** The image bundles `bao` (MPL-2.0). It does not bundle `vault`, which is BUSL-1.1: install it yourself if you want it in sessions, for example with `brew install hashicorp/tap/vault` on a native Mac (or `brew install openbao` for `bao`), or by mounting a `vault` binary into the container and putting it on `PATH`. devbox works without either CLI. `devbox doctor` checks the provider's CLI (`bao` or `vault`) and says how to get it.

## OpenBao login from the dashboard

With `secrets.addr` (`DEVBOX_BAO_ADDR`) and `DEVBOX_PUBLIC_URL` set, the dashboard shows **Log in to OpenBao** (**Log in to Vault** with `provider = "vault"`) and the token status ("Logged in as …, expires in N min", from `auth/token/lookup-self`, run where the token is stored). No agent or CLI is involved:

1. The button calls `POST /api/bao/login`. The server calls OpenBao's `auth/<mount>/oidc/auth_url` with `role`, `redirect_uri=<DEVBOX_PUBLIC_URL>/oidc/callback` and a fresh random `client_nonce`, remembers the returned `state` with that nonce for 5 minutes, and the browser opens the sign-in URL in a new tab.
2. After sign-in, `/oidc/callback` sees a state this flow minted, removes it (single use), and calls `auth/<mount>/oidc/callback` with `state`, `code` and the nonce. The token is written atomically to `$HOME/.vault-token`, mode 0600, where `bao` in every session finds it. When sessions run on a remote environment (the two-pod layout, where the default environment is the workers pod), the gateway sends the token to that target's helper with the `bao-token` operation, which writes it into the target's home; the gateway keeps no copy, and the token is never in a browser response or a log. `/api/bao` asks the helper to look the token up, so `logged_in` reflects the target's token. A helper without the `bao-token` feature gets a clear error on the page and in the status ("update the target helper (devbox env bootstrap)"); nothing is written silently elsewhere. The page says whether it worked and why not (already used, expired, or OpenBao's error); it never shows the code or token.
3. Any other state goes to `devbox auth-relay` as before.

The OIDC role and the OAuth client must allow `<DEVBOX_PUBLIC_URL>/oidc/callback` (and the `:443` form). OpenBao answers an unregistered redirect URI with an empty URL; the button reports that.

Security: the start route is refused on the Unix socket (which agents and the `devbox` CLI use) and needs an `Origin` header matching the host, a JSON body and the listener's normal auth (Access JWT, or the token on `DEVBOX_TOKEN_PORT`). The callback needs the same auth as the rest of the app, so only the signed-in user's browser completes it. `~/.vault-token` carries the same trust as running `bao login` in a terminal: every session and agent running as that Unix user in the pod can read it.

Every `/oidc/callback` request, for both flows, logs one line: `oidc-callback state=<first 6 chars> flow=bao|relay outcome=<claimed|replayed|unknown|expired|disconnected|failed|write-failed>`. Codes, nonces, tokens and full states are never logged.

## Settings page

`/settings` in the dashboard (`GET`/`PATCH /api/settings`) shows the gateway-wide settings below with each value's source, and saves changes to `local.toml` next to the user config, never to `config.toml`. A value is resolved as environment variable, then `local.toml`, then `config.toml`, then the default. One set by an environment variable is read-only on the page, which names the variable. Where a setting also takes an older variable name, the new name wins and the page names whichever one set it. A wrong-typed value in a file is ignored and the next layer shows through. The page writes with a small TOML writer: other keys stay, hand-written comments in `local.toml` do not, and a `local.toml` that doesn't parse is left untouched and the save is refused. Saving is a dashboard-only user action like the others in [Acting as the user](#acting-as-the-user): an agent on the control socket can read settings but not change them.

| Setting | Key in `local.toml` | Environment variable | Takes effect |
| --- | --- | --- | --- |
| Default environment | `general.default_environment` | `DEVBOX_DEFAULT_ENVIRONMENT` | After a gateway restart |
| Default workspace | `general.workspace` | `DEVBOX_WORKSPACE` | At once |
| Open target | `general.open_target` | `DEVBOX_OPEN_TARGET` | Sessions started afterwards |
| Login days | `general.login_days` | `DEVBOX_LOGIN_DAYS` | Next login |
| Claude remote control | `agents.claude_remote_control` | `DEVBOX_CLAUDE_REMOTE_CONTROL` | After a gateway restart |
| Spawned PR flow | `spawn.pr_flow` | `DEVBOX_SPAWN_PR_FLOW` | Sessions started afterwards |
| PMs approve child plans | `pm.approve_child_plans` | `DEVBOX_PM_APPROVE_CHILD_PLANS` | At once |
| Claude in Chrome | `agents.claude_in_chrome` | `DEVBOX_CLAUDE_IN_CHROME` | After a gateway restart |
| Nudge kinds | `messages.nudge` | none | At once |
| Nudge delay | `messages.nudge_after` | none | At once |
| Batch window | `messages.batch_window` | none | At once |
| Prompt wake delay | `messages.waiting_after` | none | At once |
| Show hand-off and open items on start | `hooks.session_state` | none | At once |
| Tell the agent which items you ticked | `hooks.needs_notice` | none | At once |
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
| Secrets provider | `secrets.provider` | `DEVBOX_SECRETS_PROVIDER` | After a gateway restart |
| Secrets address | `secrets.addr` | `DEVBOX_SECRETS_ADDR` or `DEVBOX_BAO_ADDR` | After a gateway restart |
| Secrets namespace | `secrets.namespace` | `DEVBOX_SECRETS_NAMESPACE` | After a gateway restart |
| OIDC role | `secrets.oidc_role` | `DEVBOX_SECRETS_OIDC_ROLE` or `DEVBOX_BAO_ROLE` | After a gateway restart |
| OIDC mount | `secrets.oidc_mount` | `DEVBOX_SECRETS_OIDC_MOUNT` or `DEVBOX_BAO_MOUNT` | After a gateway restart |
| Kubernetes auth role | `secrets.k8s_role` | `DEVBOX_SECRETS_K8S_ROLE` or `DEVBOX_BAO_K8S_ROLE` | Next `devbox bao-elevate` |
| Default widget layout (saved from a session's layout menu, not shown on the Settings page) | `widgets.layout` | none | At once |

The page also has **Security** (auth mode, `DEVBOX_USER_ACTIONS`, and **Rotate access token**, which signs every other browser out), **About** (version, install type, the log location and `devbox doctor` output) and **Restart gateway**. Restart ends the process; launchd (`KeepAlive`) or the container restart policy starts it again, and sessions, which live in Zellij, are reattached. Rotating the token and restarting are dashboard-only user actions like saving a setting.

**Environments** lists every target with the file it comes from and has **Test**, **Bootstrap** and **Doctor** for each one. Test reaches the target (for Kubernetes, finds its one ready pod), prints its `python3` version and greets the helper without installing anything; when the helper is missing or another release it says so, and Bootstrap installs or updates it (the same as `devbox env bootstrap <name>`). Doctor shows `devbox doctor` as the target's helper sees it.

**Add environment** and **Edit** write `$DEVBOX_STATE_DIR/environments.local.yaml`, never `DEVBOX_ENVIRONMENTS`, which is often a read-only mount (compose, a ConfigMap) or a tracked file with comments. An entry there replaces the environments file's entry of the same name; **Copy to edit** on a file entry starts one. Removing it brings the file's entry back. An entry of the environments file itself can't be removed from the page: edit that file. The form covers the keys devbox reads: `host`, or `context`, `namespace`, `selector` and `container`, plus `path`, `auto_bootstrap` and the per-environment `claude_remote_control` and `claude_in_chrome` overrides. Changes apply to new sessions and reconnects at once; connected sessions keep their connection. The page refuses to remove the default environment or one that sessions use. Saving and removing are dashboard-only user actions; Test is dashboard-only, and Bootstrap stays open to `devbox env bootstrap` over the control socket.

**Peers** and **Privacy** are placeholders until gateway pairing and telemetry consent ship.

The native macOS install no longer exports `DEVBOX_OPEN_TARGET` or `DEVBOX_LOGIN_DAYS`; their defaults there are `local` and `365`, so the page can change them. A Mac installed earlier keeps the exported values, which show as set by the environment until the install is upgraded and the launchd job reloaded.

## Updates

The gateway asks GitHub for the latest devbox release (`GET https://api.github.com/repos/cvillarr23/devbox/releases/latest`, or the newest releases on the `pre-release` channel) once per `updates.check_every` (default `6h`, at least `15m`). It sends the previous answer's ETag, so an unchanged release costs nothing against the rate limit. It sends nothing about the install and makes no other calls. The request goes through `HTTPS_PROXY` and the CA bundle from `DEVBOX_CA_CERTS` like the rest of devbox. Drafts are never offered, and pre-releases only on the `pre-release` channel. The last answer is kept in `<state>/updates.json`.

`updates.mode` is `notify` by default: the dashboard shows "devbox vX.Y.Z is available" with the release notes, `devbox doctor` reports it under `update`, and `GET /api/updates` returns `{current, latest, available, kind, mode, channel, checked_at, error, instructions, helpers}`. What it offers depends on the install (`kind`):

| Install | Offers |
|---|---|
| Native macOS (`native`) | Update now, which runs the installer for the new release ([macOS: Upgrade](macos-native.md#upgrade)); `auto` mode installs it by itself |
| Docker Compose (`docker`) | The commands to pull the new release; the container never replaces its own image |
| Kubernetes (`kubernetes`) | Nothing to run: Argo CD and its Image Updater manage the release |

On a native install, **Update now** (`POST /api/updates/apply`, a dashboard-only user action) and `devbox update` install the release, and `auto` mode installs it by itself at a safe moment inside `updates.window`; see [macOS: Updating from devbox](macos-native.md#updating-from-devbox). The apply route answers `409 {"error": "busy", "reason"}` while an agent is working or waiting, someone is typing or a session is starting, unless the body has `"force": true`, and `409 {"error": "unverified"}` for a release without signed checksums unless it has `"unverified": true`. `GET /api/updates` also reports `safe` (`{ok, reason}`), `running` and `last_result`, the outcome of the last update. `updates.notify_pms` sends that outcome as an `update` message to each top-level PM session.

`devbox update [--check] [--yes] [--force] [--allow-unverified]` asks for a fresh check, prints what is available and, on a native install, runs the installer after asking (`--yes` skips the question). On Docker and Kubernetes it prints the instructions.

`helpers` lists the release each connected SSH or remote helper reported. With `auto_bootstrap` they follow the gateway's release on their own (see [Hooks and bootstrap](#hooks-and-bootstrap)). `off` stops the checks.

## Acting as the user

Two routes type into an agent's terminal on the user's behalf:

- `POST /api/sessions/{name}/prompts/{id}/answer` answers a pending prompt (a permission, a question, a plan approval, folder trust). Body: `{"choice": "yes"}`, `{"choice": "no_note", "text": "…"}` or `{"answers": {"<question>": "<label>"}}`.
- `POST /api/sessions/{name}/input` types one line into an agent that is idle or done: `{"text": "…", "pane"?: "0"}`.

Both return `200 {"result": "delivered"}`, `409 {"error": "stale", "prompt": <current prompt or null>}` when the prompt was already answered or the screen no longer shows it, `423 {"error": "busy", "reason"}` while another answer holds the prompt or the user is typing into that session, `503 {"error": "target offline"}` when a remote target isn't connected (never queued), and `501` when the target's helper is too old to answer (update it with `devbox env bootstrap`).

Delivery types only what the screen confirms. It claims the prompt by id, dumps the agent's pane, checks the dialog's text and the label next to the key it is about to press, and repeats that check before every keystroke. A mismatch types nothing more. Answers and message nudges share one lock per session, so a nudge never lands inside an answer. For a remote session the same steps run in the target's helper, next to its Zellij.

Who can call them:

- Both routes are refused on the Unix socket, which agents and the `devbox` CLI use, and need an `Origin` header matching the host, a JSON body and the listener's auth. The `devbox` CLI, the MCP server and the remote helper's request queue have no operation that reaches them, and the helper accepts `answer` and `input` only from the gateway's own connection.
- An agent that can read the gateway's token file can call the HTTP API as the user. That is the case for sessions in the gateway's own environment (`local`), which run as the same Unix user. With Cloudflare Access or the auth proxy in front, set `DEVBOX_USER_ACTIONS=access-only` so the token listener can't act. Sessions in a separate runtime (a workers pod or an ssh target) never see the token.
- On a remote target an agent can write any pane's prompt record, so the record is never trusted to describe the screen: without the matching dialog on screen, nothing is typed.

Every attempt, including stale, busy and failed ones, appends a `user_action` record to the target session's event log (`devbox events --type user_action`), with the viewer (the Access email, or `token`/`proxy`), the listener policy, the choice, and any text the user typed (capped at 2 KiB). An answer sent from a PM's page is copied to the PM's log too.

## Network behavior

Only the HTTP gateway is exposed (plus its token port, if `DEVBOX_TOKEN_PORT` is set). Individual ttyd servers, VNC, websockify, and forwarded preview ports listen on container loopback. SSH and Kubernetes exec connections originate from devbox. Remote helpers do not expose an inbound network listener.

Browser requests and remote forwarding use argument lists and quoted SSH commands. Environment targets come from operator-mounted configuration; the API does not accept arbitrary backend addresses. HTTP requests reject cross-origin mutations, and each viewer must claim a link before acknowledging it.

Behind a reverse proxy, forward the public `Host` header unchanged. The cross-origin check compares the `Origin` header's host with `Host`, so a proxy that rewrites `Host` to the upstream address makes every mutation fail with 403. When TLS ends at the proxy, set `DEVBOX_TRUST_PROXY=1` (with the proxy sending `X-Forwarded-Proto`) or `DEVBOX_SECURE_COOKIE=1` so the login cookie is `Secure`.

A PM session's page follows its children through one long-lived server-sent event stream (`GET /api/sessions/{name}/tree/events`). The response sets `X-Accel-Buffering: no` and `Cache-Control: no-store`, and sends a comment line every 25 seconds, under the usual 100-second proxy idle timeout. A proxy that buffers responses regardless of that header delays every update, so turn buffering off for `/api/`. Browsers allow about six HTTP/1.1 connections per host. Over HTTP/2, which most TLS front ends speak, streams share one connection. Over plain HTTP/1.1, several PM tabs plus their terminal WebSockets can reach that limit, and further requests then wait.

In `proxy` authentication mode, protect the whole gateway, including `/s/`, `/browser/`, and `/api/`, with the upstream authentication layer. There is no token form: `/login` redirects to the dashboard (the [token port](#token-port), if set, keeps its own). For local trials, use the default token mode and port-forwarding.

`cloudflare-access` mode removes the token form and verifies the Access JWT on every HTTP request and WebSocket upgrade, including `/s/`, `/browser/`, and `/api/`. The JWT comes from the `Cf-Access-Jwt-Assertion` header, falling back to the `CF_Authorization` cookie. Devbox checks the RS256 signature against the team's keys at `https://<team domain>/cdn-cgi/access/certs`, plus `aud`, `iss=https://<team domain>`, `exp` and `nbf` with 30 seconds of leeway. Keys are cached by `kid`; an unknown `kid` triggers a refetch, at most once every 30 seconds, and devbox rejects every request while it has no keys. Unlike `proxy` mode, a request that bypasses Access, such as one sent straight to the ClusterIP from another pod, gets `401`. `/healthz` stays open for probes. Startup fails if the team domain or AUD is missing. The pod must be able to reach the team domain over HTTPS.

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
- Claude in Chrome needs `bridge.claudeusercontent.com:443` allowed by the proxy ([host Chrome](host-chrome.md)).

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

## Elevated OpenBao access (`devbox bao-elevate`)

A session normally holds only its kubernetes-auth baseline token. For more, `devbox bao-elevate` asks [bao-broker](https://github.com/cvillarr23/bao-broker), which pushes an ntfy approval request to a phone:

```bash
devbox bao-elevate --reason "rotate the grafana key" --paths secret/grafana/* --ttl 1h
export BAO_TOKEN=$(cat ~/.../sessions/<session>/bao-token)   # the command prints the exact line
devbox bao-elevate --exec -- bao kv get secret/grafana/key   # or run one command with the token
devbox bao-elevate --revoke                                  # revoke early and delete the file
```

1. `POST <addr>/v1/auth/kubernetes/login` with `{role: secrets.k8s_role, jwt: <contents of $DEVBOX_BAO_JWT_FILE>}` gives a baseline token. No CLI is involved. It is held in memory only; `~/.vault-token` is never read or written.
2. `POST $DEVBOX_BAO_BROKER_URL/v1/requests` with `Authorization: Bearer <baseline>`, `X-Devbox-Session` and `{reason, paths, ttl}`.
3. `GET /v1/requests/{id}/wait` is long-polled in 30 s rounds, up to `--timeout` seconds (default 180). Denial, expiry and timeout exit non-zero.
4. The wrapping token is unwrapped against `<addr>`: `BAO_ADDR`, falling back to `VAULT_ADDR` (the other way round with `provider = "vault"`), then `secrets.addr`, then `http://openbao.openbao.svc:8200` for OpenBao. Every call sends `X-Vault-Namespace` when `secrets.namespace` is set. The token is written to `$DEVBOX_STATE_DIR/sessions/<session>/bao-token`, mode 0600. If the unwrap fails, the wrap was used or expired, so the command warns of possible interception and revokes.

`--paths` is informational: the approver sees it, but the token gets the broker's fixed elevated policy.

## Privileged SSH (`devbox ssh-elevated`)

Two tiers keep root on an SSH target behind the same phone approval as `devbox bao-elevate`:

- **Routine:** the mounted key logs in to an unprivileged account. Create it on the target with
  `scripts/setup-ssh-target.sh` (run as root; Linux and macOS):

  ```bash
  sudo scripts/setup-ssh-target.sh --pubkey devbox.pub [--user devbox] [--group systemd-journal]
  ```

  It creates the user if needed: `useradd` with a locked password on Linux; a standard
  (non-admin) account via `sysadminctl` on macOS, added to `com.apple.access_ssh` when Remote
  Login is limited to some users. It writes the key as the account's only `authorized_keys`
  line with `restrict,pty` (no port, agent or X11 forwarding), and refuses a user in `sudo`,
  `wheel`, `admin`, `docker`, `lxd`, `libvirt` or `disk` unless `--allow-privileged`.
  `--group` adds harmless extras, such as `systemd-journal` to read the journal on Linux.
  Re-running replaces the key.
- **Privileged:** the key for an account that can `sudo` lives only in OpenBao, at a KV v2 path
  the session's baseline policy can't read and the broker's elevated policy can. It is never
  mounted:

  ```bash
  devbox ssh-elevated --reason "restart docker" HOST -- sudo systemctl restart docker
  devbox ssh-elevated HOST                       # interactive shell, reusing a current elevation
  devbox ssh-elevated --path secret/x/ssh HOST -- id
  ```

  The key's fields are `id_ed25519` (private key), `known_hosts` (the target's host key) and
  optional `config` (an OpenSSH config that defines `HOST`, for example
  `Host box-admin` / `HostName 192.0.2.10` / `User admin`; without it `HOST` resolves through
  your own `~/.ssh/config`). Store them with
  `bao kv put secret/devbox-admin/ssh id_ed25519=@key known_hosts=@known_hosts config=@config`.
  On the target, authorize the public key with `restrict,pty` too.

How `ssh-elevated` runs:

1. With `--reason` it first asks the broker for an elevated token, exactly as
   `devbox bao-elevate --reason`, with the KV path as the request's `paths`. Without it, it uses
   the session's current elevated token and fails if there is none.
2. The KV v2 secret at `<path>` is read over HTTP with that token (`--path`, else `DEVBOX_SSH_ELEVATED_PATH`): `GET /v1/sys/internal/ui/mounts/<path>` finds the mount, as the CLIs do, then `GET /v1/<mount>/data/<rest>`.
3. The fields go into a fresh `mkdtemp` directory (mode 0700, files 0600) under
   `$XDG_RUNTIME_DIR` when it is writable, otherwise the system temp directory.
4. `ssh -i <dir>/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=<dir>/known_hosts
   -o StrictHostKeyChecking=yes -o BatchMode=yes -o ControlPath=none` with forwarding off
   (`-F <dir>/config` when the secret has one; `-t` with no command). The token is not in
   ssh's environment.
5. When ssh exits, or on SIGINT, SIGTERM or SIGHUP, the files are overwritten and removed.
   The exit code is ssh's.

A session that holds an elevated token can still read the key while the token lasts, so keep
`--ttl` short and `devbox bao-elevate --revoke` when finished. The key is only as gated as
everything else the session can reach: a session that can read the cluster's Secrets or an
unprivileged account that can become root bypasses it.

## Push notifications

The tab title and icon show a session's status only while the tab is open. With ntfy configured, devbox also pushes a notification when:

- a session's agent is **waiting** for input (a permission prompt or question), or
- a session's agent is **done** after working for at least `DEVBOX_NOTIFY_DONE_AFTER`.

Set `DEVBOX_NTFY_URL` and `DEVBOX_NTFY_TOPIC` to enable it; leave the URL unset to turn it off. Subscribe to the topic in the ntfy app on your phone or desktop.

Behavior:

- The notification title is `<session>: waiting` or `<session>: done`, with a short fixed body. Prompt text, message bodies and file contents are never sent.
- When `DEVBOX_PUBLIC_URL` is set, tapping the notification opens `<DEVBOX_PUBLIC_URL>/view/<session>`.
- A state must hold for a few seconds before it is announced, and one session sends at most one notification every 30 seconds, so brief flips are ignored.
- Each waiting or done transition is announced once. A done that you have already acknowledged (by opening the session) is not announced.
- Sessions already waiting or done when the server starts are not announced.
- During quiet hours nothing is sent.
- Delivery failures are logged by session name and error type only; the token and topic never appear in logs.
