# Native macOS install

devbox can run on an Apple Silicon Mac with no Docker and no SSH. The gateway (dashboard, terminals, status, messages and the MCP server) runs as you under launchd. Its `local` environment starts sessions on the Mac with your own `claude` and `codex`, using your login, settings, plugins, skills and MCP servers, plus devbox's hooks and MCP server.

Use this when the Mac is the only machine involved. To keep the gateway in Docker Desktop and reach the Mac over SSH instead, see [Mac target](mac-target.md).

## Install

You need Homebrew. Then run:

```sh
curl -fsSL https://raw.githubusercontent.com/cvillarr23/devbox/main/scripts/install-macos.sh | bash
```

From a checkout, run `scripts/install-macos.sh --from-checkout`. Releases older than the first one that ships native support are refused with a message; until that release, install from a checkout. The script:

1. Installs `python`, `zellij`, `ttyd` and (for a release) `minisign` with Homebrew if they are missing.
2. Downloads the pinned release, or `--version X.Y.Z`, checks it ([Verified releases](#verified-releases)), unpacks it and builds a Python venv for it.
3. Backs up `~/.claude.json`, `~/.claude/settings.json` and the Codex config to `backups/`, keeping the newest 5 sets.
4. Merges devbox's hooks, MCP server and plugin into your agent settings. It applies the same rules as `devbox env bootstrap` ([Mac target: own account](mac-target.md)): your hooks, MCP servers, plugins and permissions stay; a symlinked (dotfiles) file is left alone; a second run changes nothing.
5. Links `devbox`, `devbox-msg`, `devbox-notes`, `devbox-open` and `devbox-session` into `~/.local/bin`. A file of yours already there is left alone.
6. Loads the LaunchAgent and waits up to 60 seconds for the gateway. If an upgrade's gateway does not answer, it rolls back ([Upgrade](#upgrade)).

Then open http://127.0.0.1:7680 and log in with the token:

```sh
pbcopy < ~/Library/Application\ Support/devbox/data/access-token
```

| Option | Effect |
|---|---|
| `--version X.Y.Z` | Install that release (default: the release this script was pinned at) |
| `--from-checkout [DIR]` | Install from a checkout (default: the one the script is in) |
| `--port N` | Gateway port (default 7680; a re-run keeps the installed one) |
| `--workspace DIR` | Default folder for new sessions (default `$HOME`; a re-run keeps the installed one) |
| `--hostname NAME`, `--no-hostname` | Also serve devbox on `https://NAME/` ([Friendly URL](#friendly-url)); a re-run keeps it until `--no-hostname` |
| `--no-remote-control`, `--no-chrome` | Do not turn on `remoteControlAtStartup` or Claude in Chrome when you have not chosen yet; a re-run keeps them until `--remote-control` or `--chrome` |
| `--require-verified` | Refuse a release without signed checksums instead of installing it with a warning |
| `--unattended` | Never prompt: fail instead of asking for sudo (the hosts file or `caddy trust`) |
| `--status-file FILE` | Write the outcome as JSON (`state`: `running`, `ok`, `rolled_back` or `failed`) |
| `--uninstall [--purge]` | Remove devbox; see below |

## Running as a service

The gateway is a per-user LaunchAgent, `~/Library/LaunchAgents/io.github.cvillarr23.devbox.plist`. It starts at login and launchd restarts it if it exits. It binds `127.0.0.1` only. A LaunchAgent runs in your login session, so `claude` uses the login it keeps in your Keychain.

```sh
launchctl kickstart -k gui/$(id -u)/io.github.cvillarr23.devbox   # restart
launchctl print gui/$(id -u)/io.github.cvillarr23.devbox          # state
tail -f ~/Library/Logs/devbox/gateway.log                          # log
```

The gateway's `PATH` is devbox's shims, `~/.local/bin`, Homebrew, and your login shell's `PATH` as it was at install time. If you install a tool somewhere new, run the script again.

## Friendly URL

`--hostname devbox.mac` serves devbox on `https://devbox.mac/` as well as on `http://127.0.0.1:7680`. It's HTTPS because only a secure context may use the clipboard, so clipboard sync breaks on a plain `http://devbox.mac`. Setting it up asks for your password, for `sudo`, and:

1. Adds `127.0.0.1 NAME` and `::1 NAME` to `/etc/hosts` in one marked block, then flushes the DNS cache.
2. Runs `brew install caddy nss`, writes `$(brew --prefix)/etc/devbox.caddy` (`tls internal`, `reverse_proxy` to the gateway, and an `abort` for every client that isn't this Mac). Caddy listens on all addresses, because macOS lets a normal user bind port 443 only that way; other machines are dropped before they reach devbox. If the macOS firewall asks whether Caddy may accept incoming connections, you can deny it and adds an `import` of that file to your Caddyfile. Your own sites in it stay as they are.
3. Restarts Caddy with `brew services` and runs `caddy trust`. That adds Caddy's local root CA to your keychain, and to Firefox through `nss`.
4. Checks that `https://NAME/healthz` reaches devbox itself, not a Caddy error page.

The gateway then sets `DEVBOX_PUBLIC_URL=https://NAME` for session links, and `DEVBOX_TRUST_PROXY=1`, so the login cookie is `Secure` behind Caddy. Logins last 365 days (`DEVBOX_LOGIN_DAYS`) with or without a hostname.

If Firefox still warns about the certificate, set `security.enterprise_roots.enabled` to `true` in `about:config`, or import `~/Library/Application Support/Caddy/pki/authorities/local/root.crt` under Settings → Certificates → Authorities.

`--uninstall` and `--no-hostname` remove the hosts block, the site file and the `import`. Caddy and its trusted CA stay; remove them with `caddy untrust && brew services stop caddy && brew uninstall caddy nss`.

**A 503 or a blank page on `https://NAME/`:** work down this list.

1. `curl -s http://127.0.0.1:7680/healthz` (use your `--port`). `{"ok": true}` means the gateway is fine and the problem is Caddy or the name. No answer means the gateway is down: see 3.
2. `curl -sI https://NAME/healthz`. A `Server: Caddy` header with a 502 or 503 means Caddy can't reach the gateway; check that the port in `$(brew --prefix)/etc/devbox.caddy` matches the gateway's. A JSON body means it works, and the problem is the browser (cache, or the certificate).
3. `tail -n 50 ~/Library/Logs/devbox/gateway.log`. `address already in use` means another devbox, often Docker Desktop's, has the port: re-run with `--port`.
4. `launchctl print gui/$(id -u)/io.github.cvillarr23.devbox | grep -E 'state|last exit|runs'` shows whether launchd is running it, crash-looping or never started it.

## Upgrade

Run the same command, with `--version` for a specific release. Sessions, logins and the access token are kept, because they live in `data/`. Agents keep running: launchd stops the gateway and its terminals, but each session's Zellij server runs in its own process session and is reattached when the gateway starts again. The port, workspace, hostname and `--no-remote-control`/`--no-chrome` are kept too.

If the new release's gateway does not answer `/healthz` within 60 seconds, the script points `current` back at the release before it, starts that one again, deletes the failed release and exits with status 3. The gateway log has the failed start. A first install has nothing to roll back to, so it just fails.

An upgrade needs no sudo when the hostname is unchanged: the hosts file is only written, and Caddy only restarted and trusted, when something changed.

### Updating from devbox

devbox checks for new releases itself ([Updates](../guide/updates.md#updates)) and shows a banner on the dashboard when one is out. **Update now** in the banner, under Settings → System → Updates or `devbox update` installs it the same way:

1. It waits until nothing would be interrupted: no agent is working or waiting on a prompt, nobody is typing into a session and no session is starting. Update now tells you what it is waiting for and offers to update anyway; `devbox update --force` does the same.
2. It runs this release's `scripts/install-macos.sh --version X.Y.Z`. From the dashboard that runs detached with `--unattended --require-verified`, in its own process session so it outlives the gateway it restarts. `devbox update` runs it in your terminal, where it can ask for sudo.
3. The installer verifies the release, swaps it in and restarts the gateway, or rolls back as above. Its outcome goes to `data/update-status.json`, and the restarted gateway logs it, shows it on the dashboard and, with `updates.notify_pms`, sends an `update` message to each top-level PM session.

With `updates.mode = "auto"`, devbox does this by itself after the check that finds a release, at the next safe moment, and inside `updates.window` (for example `02:00-05:00`) when one is set. It only installs a release with signed checksums, never one that already failed to start, and never needs sudo: if the hosts file or Caddy would need it, the update fails and asks you to run the installer by hand. A release without signed checksums is only installed by hand, after a warning (`devbox update --allow-unverified`).

### Verified releases

From v0.3.0 each release carries `devbox-X.Y.Z.tar.gz`, `SHA256SUMS` and `SHA256SUMS.minisig`. The script checks the minisign signature on `SHA256SUMS` against the public key pinned in the script, then the tarball's checksum, and only then unpacks it. A mismatch is always refused. `DEVBOX_MINISIGN_PUBKEY` can stand in for the pinned key in a run by hand (for testing), but never in an `--unattended` or `--require-verified` run, which is what the auto-update uses. Older releases have no signed checksums: the script installs them from GitHub's source archive with a warning, or refuses them with `--require-verified`. To check a release by hand:

```sh
minisign -Vm SHA256SUMS -P RWReS++blkdCYO7fAu2/0kx7zG+U4STd0Bs91LoGhEe6o9Bfr4A+aV08
shasum -a 256 -c SHA256SUMS
```

## Uninstall

```sh
scripts/install-macos.sh --uninstall          # keep data/ and backups/
scripts/install-macos.sh --uninstall --purge  # remove those too
```

Uninstall removes the LaunchAgent, the CLI links and devbox's entries in your agent settings: its hook groups, MCP server, plugin, marketplace and skill links. If a Docker gateway's SSH helper is also bootstrapped on this account, those entries stay and now serve the helper; see [Beside the Docker gateway](#beside-the-docker-gateway). Everything else in `~/.claude` stays as it was. `remoteControlAtStartup` and the Claude in Chrome keys stay too, because once written they read the same as a choice you made. Change them in Claude Code if you want them off.

## Layout

| Path | Contents |
|---|---|
| `~/Library/Application Support/devbox/releases/` | The installed release and the one before it |
| `…/current` | Link to the active release; `agent-entry` runs the hooks and MCP server through it |
| `…/venv/` | Python environment, rebuilt when `requirements.txt` changes |
| `…/bin/` | CLI shims; sessions get this directory on `PATH` |
| `…/data/` | `DEVBOX_STATE_DIR`: access token, sessions, notes, messages |
| `…/backups/` | Agent settings as they were before each install |
| `~/.config/devbox/environments.yaml` | Optional extra environments (SSH, Kubernetes) |
| `~/.config/devbox/agent-entry` | What devbox's hooks and MCP server run; picks the install that started the session |
| `~/.config/devbox/installs.json` | The devbox installs on this account (native, SSH helper) |
| `~/Library/Logs/devbox/gateway.log` | Gateway log |

## What differs from the container

- **No Browser panel.** devbox's own Chrome needs Xvfb and noVNC, so the dashboard hides the button. `devbox-open`, `BROWSER` and auth-relay logins open links in your default Mac browser.
- **Claude in Chrome** uses the Chrome on your Mac.
- **No seccomp or AppArmor.** The container's confinement does not apply. Sessions run as you, with your files. Codex confines its own commands with Seatbelt. `devbox doctor` reports `sandbox: seatbelt`.
- **Homebrew's zellij and ttyd** replace the image's pinned builds. Agent CLIs update themselves as usual; devbox does not pin them. An upgrade from a Zellij older than 0.44 to 0.44 or later hides the running sessions: the new `zellij` can't see them, so devbox takes them for ended and starts a second copy of each. End the sessions in devbox first, then upgrade, then reconnect them. Check with `zellij --version`. Between 0.44 and 0.46.2 running sessions stay visible.
- **No helper relay.** The CLIs set `DEVBOX_NATIVE=1`. If the gateway is stopped they say so, even when the Mac also has an SSH helper in `~/.local/share/devbox` for a Docker gateway.
- **No shell setup.** devbox does not touch `~/.zshrc` or `~/.zshenv`; sessions use your shell.
- **No listening ports.** The tree node's `ports` is `null`; the scan reads Linux `/proc`.

## Beside the Docker gateway

You can also run the Docker Desktop devbox and reach this Mac from it as an SSH environment ([Mac target](mac-target.md)), for example with the native install on `--port 7681` and Docker on 7680. Install natively and bootstrap the helper in either order. The hooks and MCP server go through `~/.config/devbox/agent-entry`, which runs the code of whichever gateway started the session. So a session reports status, prompts, notes and messages to its own dashboard. A claude started from Terminal uses the native install. `~/.local/bin` keeps the native CLIs. Uninstalling either install leaves the other's sessions working. [Mac target: beside a native install](mac-target.md#beside-a-native-install) has the details.

## Troubleshooting

- **`cannot write ~/Library/LaunchAgents`**: something installed earlier with `sudo` left the folder owned by root. Run `sudo chown "$(id -un)" ~/Library/LaunchAgents` and install again. Change the folder only, not its contents: other installers' plists can stay root-owned, and launchd still loads them. The script checks this before it changes anything in `~/.claude`.
- **The gateway does not answer**: `tail -n 100 ~/Library/Logs/devbox/gateway.log`, and `launchctl print gui/$(id -u)/io.github.cvillarr23.devbox` for its state and last exit code.
- **Something else is wrong**: run `devbox report` and paste the output. It works with the gateway stopped (it then reports what this Mac can), and includes the newest errors from `gateway.log`. `devbox report --issue` opens a prefilled issue in your browser after you confirm the text.
