# Mac target: native sessions on macOS

The gateway runs in Docker Desktop as usual ([README](../../README.md#macos-apple-silicon-docker-desktop)), and the Mac itself is an `ssh` environment. Sessions created on it run natively on macOS: Zellij and the agent run on the Mac, with the Claude Code (and Codex) installed and logged in there. The browser terminal, status, notes, messages and port forwards work as on any [remote environment](../../README.md#environments).

To run the gateway on the Mac too, with no Docker or SSH, use the [native install](macos-native.md) instead.

```
browser ── gateway container (ttyd, dashboard)
              │  ssh host.docker.internal
              ▼
           macOS: ~/.local/share/devbox/remote.py ── zellij ── claude
```

## On the Mac

1. Install the tools with Homebrew:

   ```sh
   brew install python zellij
   ```

   `htop` is optional; the side pane falls back to `top`. Install Claude Code (and Codex) as you normally would, and log in once in Terminal.

   **Upgrading Zellij later:** an upgrade from a Zellij older than 0.44 to 0.44 or later hides the running sessions: the new `zellij` can't see them, so devbox takes them for ended and starts a second copy of each. End the sessions in devbox first, then upgrade, then reconnect them. Check with `zellij --version`. Between 0.44 and 0.46.2 running sessions stay visible. The same goes for any SSH target.

2. Turn on **System Settings → General → Sharing → Remote Login**, and allow your user (or the dedicated one below).

3. Choose the account sessions run as:

   - **Your own account.** Sessions use your existing Claude Code login, settings, plugins, MCP servers and repositories. The SSH key you mount into the gateway can then do anything you can on the Mac, and every container session and agent can read it. That is about as much access as a native session already has, but keep the key out of any gateway that runs work you don't trust. See [Your own account](#your-own-account) for what bootstrap changes there.
   - **A dedicated account.** `sudo scripts/setup-ssh-target.sh` creates an unprivileged user, as for any other SSH target. Log in to Claude Code once as that user, for example with `sudo -iu <user> claude`.

4. Authorize a key that belongs only to the gateway. `restrict` turns off SSH port forwarding and agent forwarding; devbox forwards ports through its helper instead. `pty` keeps terminals working:

   ```sh
   ssh-keygen -t ed25519 -N '' -C devbox-gateway -f ~/devbox/credentials/ssh/id_ed25519
   echo "restrict,pty $(cat ~/devbox/credentials/ssh/id_ed25519.pub)" >> ~/.ssh/authorized_keys
   ```

## In the gateway

Mount the key, an SSH config and `known_hosts` as in [SSH and kubeconfig mounts](../reference/configuration.md#ssh-and-kubeconfig-mounts). Docker Desktop resolves `host.docker.internal` to the Mac:

```
# credentials/ssh/config
Host mac
  HostName host.docker.internal
  User your-mac-user
  IdentityFile ~/.ssh/id_ed25519
```

```sh
ssh-keyscan host.docker.internal > ~/devbox/credentials/ssh/known_hosts
```

Then add the environment in `config/environments.yaml`:

```yaml
environments:
  mac:
    type: ssh
    host: mac
    path: [/opt/homebrew/bin, /usr/local/bin]
    auto_bootstrap: true
```

`path` puts those directories ahead of `PATH` for everything devbox runs on the target. A non-interactive SSH login on macOS gets only `/usr/bin:/bin:/usr/sbin:/sbin`, so without it `python3` is Apple's 3.9 (devbox needs 3.10 or newer) and Homebrew's `zellij` and the agent CLIs aren't found. Sessions inherit the same `PATH`.

Install the helper and check it:

```sh
docker compose exec devbox devbox env bootstrap mac
docker compose exec devbox devbox doctor
```

`doctor` reports the Mac with `platform.system: Darwin` and the Zellij and Claude Code versions found there. Choose **mac** as the environment for a new session, or set `DEVBOX_DEFAULT_ENVIRONMENT=mac` in `.env` to make it the default.

## Your own account

Bootstrap merges devbox's entries into your own Claude Code and Codex config. Back the files up before the first bootstrap:

```sh
cp -p ~/.claude.json ~/.claude.json.bak-devbox
cp -p ~/.claude/settings.json ~/.claude/settings.json.bak-devbox
```

What bootstrap adds, and nothing else:

- `~/.claude/settings.json`: one hook group per event whose command runs `~/.config/devbox/agent-entry devbox-status`, the `devbox` marketplace and `enabledPlugins["devbox@devbox"]`, and `remoteControlAtStartup` if you haven't set it.
- `~/.claude.json`: the `devbox` MCP server, and `claudeInChromeDefaultEnabled` if you haven't set it.
- `~/.codex/hooks.json`, `~/.codex/config.toml` and `~/.codex/skills`: the same for Codex.
- `~/.config/devbox/agent-entry` and `~/.config/devbox/installs.json`: see [Beside a native install](#beside-a-native-install).

Your own hooks, MCP servers, plugins and permissions stay as they are, and a second bootstrap changes nothing. The hooks and the MCP server run Homebrew's `python3` by absolute path (it's written into `agent-entry`), so Claude Code started from Terminal runs them too. They do nothing there: a hook records state only for an agent running in a devbox session. To keep Remote Control at startup or Claude in Chrome off without touching your settings, set `claude_remote_control: false` or `claude_in_chrome: false` on the `mac` environment.

To take devbox's entries out again, run this on the Mac:

```sh
python3 ~/.local/share/devbox/bootstrap.py --remove
```

## Beside a native install

The Mac can run the [native install](macos-native.md) and be the Docker gateway's SSH target on the same account, for example native on 7681 and Docker Desktop on 7680. The native install stays the default. Bootstrap the helper and install natively in either order, as often as you like:

- **One set of entries.** Both installs write the same hooks and the same `devbox` MCP server. These run `/bin/sh ~/.config/devbox/agent-entry`, and each install records itself in `~/.config/devbox/installs.json`.
- **Each session reports to its own gateway.** A gateway puts `DEVBOX_APP_DIR`, `DEVBOX_PYTHON` and `DEVBOX_BIN_DIR` in the sessions it starts. `agent-entry` runs that install's hooks and MCP server, so status, prompts, notes and messages reach the dashboard that started the session.
- **A Terminal claude** carries none of these variables, so `agent-entry` runs the native install's hooks, which do nothing outside devbox.
- **CLIs.** `~/.local/bin` links to the native install's CLIs. Sessions the helper starts have the helper's CLIs first on `PATH`. If one of them still runs a native CLI, the CLI hands over to `$DEVBOX_BIN_DIR`.
- **Codex** forwards these variables to the MCP server through `env_vars` in its `[mcp_servers.devbox]` table.
- **Uninstall.** Removing one install leaves the other working. `bootstrap.py --remove` or `install-macos.sh --uninstall` unregisters only its own install, and points `agent-entry`, the marketplace and the Codex skill links at the one that stays. Only when the last install goes are devbox's entries removed.

Sessions started before you upgrade either install lack these variables, so they run the default install's hooks until they restart.

## Claude Code login over SSH

Claude Code keeps its macOS login in the login Keychain. Processes started over SSH may not reach it, even while you are logged in at the Mac. In that case `claude` in a devbox session asks you to log in although Terminal doesn't. If that happens, create a long-lived token in Terminal and give it to SSH logins through `~/.zshenv`, which zsh reads for non-interactive commands too:

```sh
claude setup-token                                  # prints a token; copy it
(umask 077; pbpaste > ~/.config/claude-token)
echo 'export CLAUDE_CODE_OAUTH_TOKEN="$(cat ~/.config/claude-token 2>/dev/null)"' >> ~/.zshenv
```

## What differs from a Linux target

- Agent processes are found through `sysctl` and `libproc` instead of `/proc` (`app/devbox/agents/proc_info.py`). Agents must run as the SSH user, which they do.
- Listening ports are not reported: the tree node's `ports` is `null`. The scan reads `/proc`.
- `devbox doctor` shows no AppArmor or seccomp confinement for a Mac target; macOS has neither. Codex uses its macOS Seatbelt sandbox.
- Claude Code's managed settings path is `/Library/Application Support/ClaudeCode/managed-settings.json`; bootstrap still installs only user-level hooks.

CI runs the test suite and `tests/smoke/mac_target_smoke.py` on an Apple Silicon `macos-latest` runner, which SSHes to itself. The checks that need a real Mac (Docker Desktop's `host.docker.internal`, the Keychain) are in [validation](../operations/validation.md#native-mac-target).
