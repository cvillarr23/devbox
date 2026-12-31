# Devbox

Devbox is a self-hosted development environment with browser terminals, Claude Code, Codex and Pi status, session notes, messaging between agent sessions, and on-demand Chrome through web VNC. It runs on Docker, Kubernetes or natively on a Mac, and works on the local container or on managed SSH and Kubernetes targets.

Each installation serves one trusted user. To give several people an environment, deploy one instance each.

## Runtime prerequisites

Codex uses Bubblewrap's private namespaces for normal sandboxed tool execution.
Default container policies block those operations. Devbox ships a dedicated
AppArmor profile and a seccomp policy derived from Docker's default: other
blocked syscalls stay blocked, while namespace/mount operations are enabled.
Kernel namespace ownership checks, an unprivileged UID, dropped outer
capabilities, and Codex's own filesystem/approval policies remain in force.

On Linux hosts with AppArmor, install the profiles before starting devbox:

```sh
sudo bash scripts/install-runtime-profiles.sh
```

This installs only `/etc/apparmor.d/devbox-workspace` and
`/var/lib/kubelet/seccomp/devbox.json`; it does not change global sysctls or
existing profiles. Run it on each eligible Kubernetes node. Set
`DEVBOX_KUBELET_SECCOMP_ROOT` if the kubelet uses another seccomp directory.
On Docker hosts without AppArmor, set `DEVBOX_APPARMOR_PROFILE=unconfined`;
for Kubernetes without AppArmor, use an overlay selecting AppArmor's
`Unconfined` type while retaining the provided seccomp policy.

See [OpenAI's sandbox prerequisites](https://learn.chatgpt.com/docs/sandboxing)
and [Docker's seccomp documentation](https://docs.docker.com/engine/security/seccomp/).

## Docker quickstart

```sh
git clone https://github.com/cvillarr23/devbox.git
cd devbox
mkdir -p workspace
cp .env.example .env
docker compose up -d --build
docker compose exec devbox sh -c 'cat /data/access-token; printf "\n"'
```

Open <http://localhost:7680> and enter the access token. Create a session, choose its environment, and open its terminal. Change `DEVBOX_HOST_PORT` if port 7680 is already occupied.

Home, agent login configuration, Chrome's profile, and session state persist in Docker volumes. Projects use the directory configured by `DEVBOX_PROJECTS`. Mounted writable directories must be owned by UID/GID 1000. The image contains no credentials; log in to the agent CLIs from a terminal or supply your configuration at runtime.

To log `gh` in, use **Settings → GitHub** in the dashboard ([GitHub login](docs/guide/github.md)), or run `gh auth login` in a session and choose the device-code flow, which needs no loopback callback. The token is stored in `~/.config/gh` and persists in the home volume; nothing is baked into the image.

Images are published for `linux/amd64` and `linux/arm64` under the same tag, so Docker pulls the native build. The image includes pinned Codex, Claude Code, Zellij, ttyd, Node, Python, kubectl, the GitHub CLI (`gh`), the OpenBao CLI (`bao`), Go (`go`, `gofmt`, `gopls`; module cache under `~/go`), nano, less, and Chrome versions. Agent self-update is disabled; Codex and Claude Code versions change only through a new release (see [configuration](docs/reference/configuration.md#agent-versions)). Pi is not included: install Pi 1.12.0 or newer and log in on the target; devbox loads its own managed extension with `--extension` (including for a manual `pi` run in a session, through its `pi` shim) and never writes `~/.pi`. Extend the Dockerfile for project-specific dependencies, or [unpack a package into the home folder](docs/reference/configuration.md#extra-packages) for one session.

Pull requests from branches in this repository also publish `ghcr.io/cvillarr23/devbox:pr-<number>` (plus `sha-<short>`) once CI passes, so a change can run in a real pod before merge. Fork PRs publish nothing. Delete stale `pr-*` tags from the package page.


## macOS (Apple Silicon, Docker Desktop)

Devbox runs natively on `linux/arm64`, so Docker Desktop doesn't emulate it. Docker Desktop's Linux VM has no AppArmor, so select the unconfined AppArmor profile; the custom seccomp filter and Codex's own sandbox stay enabled. Point `DEVBOX_PROJECTS` at a directory Docker Desktop shares (`/Users` is shared by default):

```sh
cp .env.example .env
sed -i '' 's/^DEVBOX_APPARMOR_PROFILE=.*/DEVBOX_APPARMOR_PROFILE=unconfined/' .env
sed -i '' "s|^DEVBOX_PROJECTS=.*|DEVBOX_PROJECTS=$HOME/dev|" .env
docker compose up -d --build
docker compose exec devbox devbox doctor
```

`devbox doctor` should report `platform.machine: aarch64`, `confinement.seccomp: 2`, `confinement.apparmor: null` (the VM's kernel has no AppArmor, so there is no label to read) and `sandbox.supported: true`. Docker Desktop's file sharing maps ownership of bind-mounted files, so the container's UID 1000 can write files you own in the projects directory.

The in-container Chrome (Google Chrome for Linux arm64) works through the **Browser** panel as on Linux. It is a separate profile from your Mac's Chrome.

### Work Mac (released image, no build)

On a work laptop, use the work profile. It pulls a pinned release instead of building one, and keeps the work logins for claude, codex and gh in their own volumes. No clone, personal credentials or dotfiles are needed:

```sh
mkdir -p ~/devbox-work/config ~/work && cd ~/devbox-work
TAG=$(curl -fsSL https://api.github.com/repos/cvillarr23/devbox/releases/latest \
  | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p')
BASE=https://raw.githubusercontent.com/cvillarr23/devbox/$TAG
curl -fsSLo compose.yaml "$BASE/compose.work.yaml"
curl -fsSLo config/seccomp-docker.json "$BASE/config/seccomp-docker.json"
curl -fsSLo .env "$BASE/.env.work.example"
sed -i '' "s|^DEVBOX_PROJECTS=.*|DEVBOX_PROJECTS=$HOME/work|" .env
docker compose pull && docker compose up -d
docker compose exec devbox sh -c 'cat /data/access-token; printf "\n"'
```

Open <http://localhost:7680>, enter the token, create a session and log in from its terminal:

- `claude`: open the printed URL on the Mac and paste the code back.
- `codex login --device-auth`
- `gh auth login --web`

Put work repos under `~/work`. [docs/install/work-machine.md](docs/install/work-machine.md) covers more:

- a `compose.override.yaml` for SSH keys, kubeconfig and more project mounts;
- a corporate proxy and CA bundle;
- Claude on Bedrock or Vertex;
- choosing components;
- upgrading.

To run sessions natively on the Mac instead, with the Claude Code installed there, add the Mac as an SSH environment: see [Mac target](docs/install/mac-target.md).

### Native install (no Docker)

The whole of devbox can also run natively on an Apple Silicon Mac, with no Docker and no SSH. The gateway runs as you under launchd on `127.0.0.1:7680`, and sessions run your own Claude Code and Codex with your settings and MCP servers. One script installs, upgrades and uninstalls it:

```sh
curl -fsSL https://raw.githubusercontent.com/cvillarr23/devbox/main/scripts/install-macos.sh | bash
pbcopy < ~/Library/Application\ Support/devbox/data/access-token   # then open http://127.0.0.1:7680
```

Add `--hostname devbox.mac` to also serve it on `https://devbox.mac/` through Caddy. The Browser panel and the container's confinement are not available natively. See [Native macOS install](docs/install/macos-native.md).

### Reporting a problem

`devbox report` prints a redacted diagnostics block (versions, `doctor`, environment shape, session states and recent errors) to paste into a chat or an issue. It removes secrets, emails and home paths; prompts and transcripts are never included. In the container run `docker compose exec devbox devbox report`. `devbox report --issue` shows the exact text, asks to confirm, then opens a prefilled issue on this public repository in your own browser, with no `gh` and no token. If the report is too long for a link, the issue carries a summary and the full report goes to your clipboard. Read the text before you confirm: the issue is public.

`devbox stats` shows this install's sessions, estimated cost and reliability numbers per day, from local data only; sessions in the two-pod layout and on remote targets can run it too. See [Session usage](docs/guide/usage.md#devbox-stats-usage-cost-and-reliability-over-days).

## Kubernetes quickstart

```sh
kubectl create namespace devbox
kubectl -n devbox apply -k deploy/kubernetes
kubectl -n devbox rollout status deployment/devbox
kubectl -n devbox exec deployment/devbox -- sh -c 'cat /data/state/access-token; printf "\n"'
kubectl -n devbox port-forward service/devbox 17860:7680
```

Open <http://localhost:17860>. The manifests use one replica, a 20Gi ReadWriteOnce PVC for home and state, a 40Gi one for `/workspace`, a ClusterIP Service, health probes, and a memory-backed `/dev/shm`. Customize storage, resources, and environment configuration with Kustomize. The default ServiceAccount token is not mounted.

A container or pod replacement ends local processes. Project files, notes, browser profile, and session definitions persist; local sessions are restored when devbox starts, with the agent resuming its last conversation. A session still stopped reconnects, and resumes the agent, when you open its page (unless turned off in its settings), or use **Reconnect**. Reconnect never replays previous shell commands.

Back up, restore, upgrade and roll back as described in [docs/operations/README.md](docs/operations/README.md).

## Shell and private dotfiles

New local terminal panes use Zsh and a pinned Oh My Zsh installation. The
first startup seeds shell configuration only when it is absent. Existing
custom shell files are preserved, and existing panes keep their running shell.

Supply personal dotfiles at runtime, for example at `~/dev/dotfiles`, then run:

```sh
devbox-setup-home --dotfiles "$HOME/dev/dotfiles"
```

Devbox knows nothing about the checkout's layout. After seeding its own shell
files it backs up any custom `~/.zshrc` and `~/.zshenv`, then runs the
checkout's documented installer, `install.sh`, as the session user from inside
the checkout. Use `--dotfiles-installer PATH` (relative to the checkout) to run
a different script. What the installer sets up (shell files, Roo Coder, agent
plugins, skills, MCP registrations) and how it preserves existing registrations
is the dotfiles repo's business. Choose components by forwarding the
installer's own arguments with a repeatable `--dotfiles-arg`, for example
`--dotfiles-arg=--no-roo-coder`. Omit `--dotfiles` to run no installer at all;
the image's shell seeding works on its own. Restart your shell with `exec zsh`
or create a new session afterwards.

`--roo-coder` is a deprecated no-op that prints a warning.

The installer runs only when you invoke `devbox-setup-home --dotfiles` or press
Sync or Run installer in Settings → System → Dotfiles, never automatically at startup, and devbox never downloads private repos. No private
dotfiles, Git credentials, secrets, or Roo Coder source are included in the
public image. Clone or copy the checkout yourself, or mount it using your own
configuration. A copy without its `.git` directory works for the installer, but
[status and sync](docs/guide/dotfiles.md) need a Git clone.

The shell setup keeps the image's Claude launcher working and uses the local
`devbox` CLI instead of a dotfiles shortcut to a separate host. Agent settings,
hooks, account credentials, and plugin configuration are not replaced.

### Agent hooks when settings are dotfiles-managed

If your dotfiles link `~/.claude/settings.json` or `~/.codex/hooks.json`,
devbox never writes through the link (bootstrap, `devbox-setup-home` and
startup all skip it). Add the hook entries to your dotfiles instead. For each
event in the agent's `hooks` object, add a command group:

```json
{"hooks": {"SessionStart": [{"hooks": [{"type": "command", "timeout": 5,
  "command": "python3 ~/.local/share/devbox/devbox-status hook --agent claude"}]}]}}
```

Use `--agent codex` in `hooks.json`. Pi needs no hook entries: its managed extension is loaded with `--extension` at launch and does nothing outside a devbox session. Cover the events devbox uses: SessionStart,
UserPromptSubmit, PreToolUse, PostToolUse, PermissionRequest, Stop and
SessionEnd (timeout 3), plus Notification for Claude (matcher
`permission_prompt|elicitation_dialog`) and Interrupt for Codex (timeout 3).
The `devbox-status hook` command does nothing outside devbox, so the entries are safe on
machines without it. The helper path on a bootstrapped host is
`python3 ~/.local/share/devbox/devbox-status`; on the image, `/opt/devbox/app/devbox-status`
(already covered there by managed settings). To enable Claude remote control
add `"remoteControlAtStartup": true` yourself. `devbox doctor` shows per target
whether hooks and remote control are active.

## Environments

Edit `config/environments.yaml` for Docker or `deploy/kubernetes/environments.yaml` for Kubernetes:

```yaml
environments:
  local:
    type: local
  server:
    type: ssh
    host: development-server
  project-pod:
    type: kubernetes
    context: development
    namespace: development
    selector: app=project-workspace
    container: workspace
```

SSH targets use aliases from the mounted `~/.ssh/config`, strict host-key verification, and key authentication. Kubernetes targets use a supplied kubeconfig. Omit `context` to use devbox's in-cluster ServiceAccount instead. devbox then ignores `KUBECONFIG` and `~/.kube/config` and uses only the pod's ServiceAccount token, so the token must be mounted (`automountServiceAccountToken: true` or a projected token) or the environment fails to connect; `deploy/kubernetes/gateway-exec-role.yaml` is an optional, exec-only Role and binding for it. The [two-pod layout](docs/operations/README.md#two-pod-deployment-kubernetes) uses it. The selector must match exactly one running pod with the named container ready. Use dedicated credentials scoped to the intended targets.

Remote targets require Python 3.10+, Zellij, and the desired agent CLIs, on Linux or macOS ([Mac target](docs/install/mac-target.md)). `path: [dirs]` on an environment puts those directories ahead of `PATH` on the target, for tools a non-interactive SSH login doesn't find. Install the user-scoped helper explicitly:

```sh
docker compose exec devbox devbox env list
docker compose exec devbox devbox env bootstrap server
```

Bootstrap installs under `~/.local/share/devbox`, merges only devbox's user hooks, and preserves other hooks/settings. Codex user hooks require review in `/hooks`. For ephemeral pods, prepare dependencies in the target image and rerun bootstrap after replacement. The helper does not install operating-system packages or start an agent. When a target's helper reports a different release than devbox, devbox logs a warning and still connects if the protocol is supported. Set `auto_bootstrap: true` on an environment to have devbox run bootstrap itself on such a mismatch. Bootstrap writes agent hook configuration into the target's home, so leave it off for hosts you do not want devbox to change on its own. Running processes are not touched, and hooks and CLI calls use the new files on their next call.

Select the environment when creating a terminal session. Remote terminal processes and their Zellij sessions live on the target. Status, notes, and link requests travel over a separate control connection. A lost target is marked disconnected; explicitly reconnect to resolve its replacement. Devbox never follows a replacement pod automatically.

## Browser and agent commands

Chrome starts only when requested and has one persistent profile shared by this devbox's sessions. Use **Browser** to view it, **Back to terminal** to hide it, and **Stop shared browser** to release its processes.

The Browser panel syncs text clipboards both ways without opening noVNC's side panel: copy in devbox's Chrome and paste anywhere in your browser, or copy in your browser and press Ctrl+V in devbox's Chrome. Your clipboard is read when the panel gains focus or the pointer enters it, so focus the panel before pasting. Clipboard text travels only over the VNC connection; it is not logged or stored. This needs a secure context (HTTPS or localhost) and works in desktop Chromium after allowing the clipboard prompt once. Firefox has no clipboard read, so it syncs devbox to your browser but not back; paste into noVNC's Clipboard side panel instead. Safari asks for permission on each read; the same side-panel fallback applies. Images and files are not synced.

```sh
devbox-open --target remote https://example.com  # Chrome inside devbox
devbox-open --target local https://example.com   # The user's viewing browser
devbox forward 3000                             # Selected remote localhost server
```

For a remote preview, open the URL returned by `devbox forward` with `--target remote`. That localhost URL belongs to devbox; it is not a URL for the user's local browser. Forwards listen on devbox's loopback interface and end with the session connection.

`BROWSER` and `xdg-open` use `DEVBOX_OPEN_TARGET`, normally `remote`. Agents can choose either destination using the CLI and bundled `devbox-browser` skill, or the `open_url` MCP tool (see [Configuration](docs/reference/configuration.md#mcp-server)); skills ship as a plugin (see [Skills plugin](docs/reference/configuration.md#skills-plugin)).

A local link request is queued for the session viewer and claimed once. Browser popup blocking or an absent viewer leaves a clickable pending link in the sidebar. A `pending` CLI result does not claim the page opened. Only HTTP(S) URLs without embedded credentials are accepted.

Chrome's internal sandbox is disabled by default because Docker's default seccomp policy blocks Chrome's namespace setup. It runs as the same unprivileged user inside this trusted single-user container. Set `DEVBOX_CHROME_SANDBOX=1` on a deployment whose namespace policy supports Chrome's sandbox.

Claude Code sessions on any environment can drive this Chrome with Claude in Chrome. Open **Browser**, sign in to the Claude extension once with the same claude.ai account as Claude Code, and new sessions get the browser tools. They reach the extension through Anthropic's bridge, so no native host or socket is involved. Any session or agent with that login can drive the shared, signed-in browser. See [devbox's remote Chrome](docs/install/host-chrome.md#devboxs-remote-chrome).

On a Mac, agents can also drive the host's own Chrome: Claude Code through Claude in Chrome, and other agents over CDP to a dedicated profile. See [host Chrome](docs/install/host-chrome.md).

## Clipboard

Browser terminals can't reach a system clipboard, so devbox ships copy-only helpers that send an OSC 52 sequence to the terminal, and the browser sets your local clipboard:

```sh
echo hi | clip                      # stdin, or arguments
echo hi | xclip -selection clipboard
echo hi | xsel -bi
wl-copy hi
```

`xclip`, `xsel`, `wl-copy` and `wl-paste` exist so CLIs that probe for them (`gh auth login --web`, Claude Code) find a clipboard. Read modes (`xclip -o`, `xsel -o`, `wl-paste`) exit 1 with a message, because a browser terminal can't read the clipboard safely. Every selection (clipboard, primary) maps to the browser clipboard. Payloads over 100 KB are refused. With no terminal (cron, pipes) the helpers exit 0 and write nothing. Zellij forwards the sequence to the browser without extra configuration.

## Agent status and notes

The dashboard recognizes Claude Code, Codex and Pi processes independently of hook activity. Missing hooks show **status unavailable** rather than hiding the agent. Hooks report working, waiting, completion, interruption, and exit. Completion badges clear when acknowledged.

Codex launches inside devbox use `--no-daemon` to keep terminal identity with the agent. Devbox also reads session metadata from an existing local Codex daemon when it can unambiguously match a terminal. It never reads conversation transcripts for status. PID start times prevent stale status from being attached to a reused PID.

```sh
devbox doctor
devbox-notes cat
devbox-notes append "Verified the preview"
printf '%s\n' 'Replacement notes' | devbox-notes write
```

Notes are shared with the sidebar. The widget shows them as rendered Markdown (headings, lists, tables, code blocks with a copy button, http(s) links, no raw HTML); the Edit button switches to the text box, `##` sections fold, and task-list boxes (`- [ ]`) tick in place, merging with an agent's concurrent write. The view mode and folds are remembered per browser. Browser edits use version checks to detect conflicts. Remote CLI notes are relayed to the central store. Killing a session ends its processes and archives its notes/metadata.

The Activity widget shows the session's journal newest first, grouped by day: decisions, fixes, PRs, hand-offs, releases and blockers by default, or every entry type under All. Agents write these entries with `devbox journal add`, devbox keeps PR entries' state live, and adds a release entry (version, link, PR) once CI's GitHub release lists a merged PR of the session. Type chips, an author filter (agent, you, devbox) and search narrow the list. Click an entry to expand its text, why, command output and tags. The System chip adds the raw event log (user actions, adoptions, PR changes, prompts, merges). The hand-off status block (`devbox handoff write`) shows on top, and the form at the foot adds your own note, decision, fix, link, command or release. A session with children can switch between this session, its tree's curated outcomes (decisions, PRs, releases, fixes, blockers, hand-offs) and every entry in its tree; each child's rows show its name. The widget reads only while it is unfolded.

## Messages between sessions

Agents in different sessions message each other with `devbox-msg` (also `devbox msg`). A spawned worker learns the protocol (ask, blocker, done) from its prompt; the `devbox-msg` skill tells PMs when to use each kind.

```sh
devbox-msg who                                       # me, parent, children, siblings
devbox-msg send parent --kind question "A or B? I lean A because ..."
devbox-msg send ui-143:3 --kind review "Round 1 posted on the PR"
devbox-msg inbox --unread
devbox-msg ack --all
```

An address is `SESSION`, `SESSION:PANE`, `parent`, `children` or `siblings`. The last three resolve through the parent link `devbox spawn` records. A bare session goes to its only agent. When a session runs several agents, `send` refuses and lists their panes. The sender always comes from session detection, never from an argument.

Each message is stored in the recipient's own state directory, so it survives the recipient being offline and container restarts. Messages to a disconnected managed target wait on devbox until it reconnects. The agent hook or Pi extension shows unread messages on the next prompt or session start; a manual Pi running without the extension is woken through the CLI. Urgent kinds (`question`, `blocker`, `contract`, `review`, `github`) also hold a busy agent at the end of its turn. An idle agent gets a typed one-line pointer after about 30 seconds. Nothing is ever typed into a working or waiting agent. Session cards and the view toolbar show the unread count.

## Configuration and access

See [configuration](docs/reference/configuration.md) for variables, mounts, credential examples, and runtime behavior.

Docker binds to localhost by default. Kubernetes exposes a ClusterIP. Token authentication protects the gateway, API, terminal WebSockets, and VNC. For external access, use HTTPS and an authenticated reverse proxy. `DEVBOX_AUTH_MODE=proxy` disables app token checks and is intended only when every route is protected by that proxy. Behind Cloudflare Access, prefer `DEVBOX_AUTH_MODE=cloudflare-access`, which verifies the Access JWT itself (see `docs/reference/configuration.md`).

No host networking, privileged container, host Docker socket, or preconfigured personal secrets are required.

Telemetry is off by default, and today devbox sends nothing. See [telemetry](docs/guide/telemetry.md) for what a paired install would send, what is never sent, and how to turn it off.

## Development

How the code is organised (processes, Python packages, what may import what) is in [architecture](docs/design/architecture.md). Every doc is listed in [docs/README.md](docs/README.md).

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests
node --test 'tests/web/**/*.test.{cjs,mjs}'
```

Container integration tests exercise real ttyd/Zellij connections, Chrome/VNC, helper bootstrapping, remote notes/link relaying, and localhost forwarding. See [validation](docs/operations/validation.md).

The Driftty mobile client is pinned in `app/web/vendor/driftty`. Rebuild it with `bash app/build-driftty.sh` using Node >=22.12.

## License

Devbox code is MIT licensed. Bundled components retain their original licenses; see [third-party notices](THIRD_PARTY_NOTICES.md). The image includes the pinned ttyd corresponding source at `/usr/local/share/devbox/ttyd-source.tar.gz`.
