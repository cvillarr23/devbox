# Native macOS install

devbox can run on an Apple Silicon Mac with no Docker and no SSH. The gateway (dashboard, terminals, status, messages and the MCP server) runs as you under launchd. Its `local` environment starts sessions on the Mac with your own `claude` and `codex`, using your login, settings, plugins, skills and MCP servers, plus devbox's hooks and MCP server.

Use this when the Mac is the only machine involved. To keep the gateway in Docker Desktop and reach the Mac over SSH instead, see [Mac target](mac-target.md).

## Install

You need Homebrew. Then run:

```sh
curl -fsSL https://raw.githubusercontent.com/cvillarr23/devbox/main/scripts/install-macos.sh | bash
```

From a checkout, run `scripts/install-macos.sh --from-checkout`. Releases older than the first one that ships native support are refused with a message; until that release, install from a checkout. The script:

1. Installs `python`, `zellij` and `ttyd` with Homebrew if they are missing.
2. Unpacks the pinned release, or `--version X.Y.Z`, and builds a Python venv for it.
3. Backs up `~/.claude.json`, `~/.claude/settings.json` and the Codex config to `backups/`, keeping the newest 5 sets.
4. Merges devbox's hooks, MCP server and plugin into your agent settings. It applies the same rules as `devbox env bootstrap` ([Mac target: own account](mac-target.md)): your hooks, MCP servers, plugins and permissions stay; a symlinked (dotfiles) file is left alone; a second run changes nothing.
5. Links `devbox`, `devbox-msg`, `devbox-notes`, `devbox-open` and `devbox-session` into `~/.local/bin`. A file of yours already there is left alone.
6. Loads the LaunchAgent and waits for the gateway.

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
| `--no-remote-control`, `--no-chrome` | Do not turn on `remoteControlAtStartup` or Claude in Chrome when you have not chosen yet |
| `--uninstall [--purge]` | Remove devbox; see below |

## Running as a service

The gateway is a per-user LaunchAgent, `~/Library/LaunchAgents/io.github.cvillarr23.devbox.plist`. It starts at login and launchd restarts it if it exits. It binds `127.0.0.1` only. A LaunchAgent runs in your login session, so `claude` uses the login it keeps in your Keychain.

```sh
launchctl kickstart -k gui/$(id -u)/io.github.cvillarr23.devbox   # restart
launchctl print gui/$(id -u)/io.github.cvillarr23.devbox          # state
tail -f ~/Library/Logs/devbox/gateway.log                          # log
```

The gateway's `PATH` is devbox's shims, `~/.local/bin`, Homebrew, and your login shell's `PATH` as it was at install time. If you install a tool somewhere new, run the script again.

## Upgrade

Run the same command, with `--version` for a specific release. Sessions, logins and the access token are kept, because they live in `data/`. Agents keep running: launchd stops the gateway and its terminals, but each session's Zellij server runs in its own process session and is reattached when the gateway starts again.

## Uninstall

```sh
scripts/install-macos.sh --uninstall          # keep data/ and backups/
scripts/install-macos.sh --uninstall --purge  # remove those too
```

Uninstall removes the LaunchAgent, the CLI links and devbox's entries in your agent settings: its hook groups, MCP server, plugin, marketplace and skill links. Everything else in `~/.claude` stays as it was. `remoteControlAtStartup` and the Claude in Chrome keys stay too, because once written they read the same as a choice you made. Change them in Claude Code if you want them off.

## Layout

| Path | Contents |
|---|---|
| `~/Library/Application Support/devbox/releases/` | The installed release and the one before it |
| `…/current` | Link to the active release; hooks and the MCP entry point through it |
| `…/venv/` | Python environment, rebuilt when `requirements.txt` changes |
| `…/bin/` | CLI shims; sessions get this directory on `PATH` |
| `…/data/` | `DEVBOX_STATE_DIR`: access token, sessions, notes, messages |
| `…/backups/` | Agent settings as they were before each install |
| `~/.config/devbox/environments.yaml` | Optional extra environments (SSH, Kubernetes) |
| `~/Library/Logs/devbox/gateway.log` | Gateway log |

## What differs from the container

- **No Browser panel.** devbox's own Chrome needs Xvfb and noVNC, so the dashboard hides the button. `devbox-open`, `BROWSER` and auth-relay logins open links in your default Mac browser.
- **Claude in Chrome** uses the Chrome on your Mac.
- **No seccomp or AppArmor.** The container's confinement does not apply. Sessions run as you, with your files. Codex confines its own commands with Seatbelt. `devbox doctor` reports `sandbox: seatbelt`.
- **Homebrew's zellij and ttyd** replace the image's pinned builds. Agent CLIs update themselves as usual; devbox does not pin them.
- **No helper relay.** The CLIs set `DEVBOX_NATIVE=1`. If the gateway is stopped they say so, even when the Mac also has an SSH helper in `~/.local/share/devbox` for a Docker gateway.
- **No shell setup.** devbox does not touch `~/.zshrc` or `~/.zshenv`; sessions use your shell.

## Troubleshooting

- **`cannot write ~/Library/LaunchAgents`**: something installed earlier with `sudo` left the folder owned by root. Run `sudo chown "$(id -un)" ~/Library/LaunchAgents` and install again. Change the folder only, not its contents: other installers' plists can stay root-owned, and launchd still loads them. The script checks this before it changes anything in `~/.claude`.
- **The gateway does not answer**: `tail -n 100 ~/Library/Logs/devbox/gateway.log`, and `launchctl print gui/$(id -u)/io.github.cvillarr23.devbox` for its state and last exit code.
