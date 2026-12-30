# Architecture

How devbox is put together: the processes that run, the Python packages they're built from, and the rules for what may import what. [Layout](layout.md) explains why each path is where it is.

## Processes

```
browser ── HTTPS/WS ──► gateway (app/server.py)
                         │  dashboard pages and /static/ from app/web/
                         │  HTTP API, terminal WebSockets, Unix control socket
                         │
                         ├─► ttyd per session ─► app/terminal.py ─► zellij (local)
                         │                                       └─► ssh/kubectl ─► remote helper attach
                         │
                         └─► remote helper (~/.local/share/devbox/remote.py rpc) on each SSH or Kubernetes target

session panes: agents (Claude Code, Codex, Pi) ─► devbox CLI / MCP server ─► control socket, or the helper's request queue
               agent hooks / Pi extension ─► devbox-status hook, pi-event, pi-boundary ─► the session's state files ─► status hub ─► tree nodes, events.jsonl
```

- The **gateway** is one aiohttp process on one event loop. It owns the session registry (`Runtime`), polls every target, relays messages and PR events, and serves the dashboard.
- A **session** is a zellij session, local or on a target, running agents and shells. Each one has a ttyd that the dashboard's terminal connects to.
- The **remote helper** is a bundle of the same Python code, installed under `~/.local/share/devbox` on each target. The gateway talks to it over SSH or `kubectl exec`: JSON lines on `rpc`, a terminal on `attach`, and one TCP stream per `forward`.
- Agents reach devbox through the **CLI** (`devbox`, `devbox-msg`, ...) and the **MCP server**. Both call the same functions, which go to the gateway's control socket, or to the helper's request queue on a target.

## Packages

All package code is in `app/devbox/`, one subpackage per area. The only Python files left directly in `app/` are the path-stable [launchers](#launchers) and `remote_install.py`. Each package's `README.md` lists its modules, what it may import, and where its tests and docs are.

| Package | What it does |
|---|---|
| [`cli`](../../app/devbox/cli/README.md) | Process entry points: the CLI, the MCP server, the agent status hook, notes, and the ttyd terminal entry |
| [`gateway`](../../app/devbox/gateway/README.md) | The HTTP and WebSocket server and access auth |
| [`remote`](../../app/devbox/remote/README.md) | The helper that runs sessions on a target |
| [`runtime`](../../app/devbox/runtime/README.md) | Starting, spawning, killing and polling sessions, the status hub, notifications, the browser, the clipboard |
| [`install`](../../app/devbox/install/README.md) | Hooks and MCP registration, the helper bundle, the native macOS install, diagnostics, bug reports, releases and updates |
| [`ci`](../../app/devbox/ci/README.md) | The PR watcher (PR events into messages and the journal) and CI waits |
| [`messaging`](../../app/devbox/messaging/README.md) | Messages between sessions, routing, the agent hook's context |
| [`widgets`](../../app/devbox/widgets/README.md) | The sidebar widget store and the widgets' operations: needs, todo, journal, board |
| [`secrets`](../../app/devbox/secrets/README.md) | OpenBao/Vault logins, tokens, elevation, the OIDC relay |
| [`agents`](../../app/devbox/agents/README.md) | Finding Claude, Codex and Pi processes, the state their hooks or extension report, harness descriptions, reading and answering agent prompts, typing into panes |
| [`store`](../../app/devbox/store/README.md) | Sessions on disk, user config, the settings registry, environments, work items, the event log |

`app/devbox/paths.py` has `APP_ROOT`, the directory that holds the launchers. Code that needs a file of its own (`web/`, `devbox-status`, the bundle's `layout.kdl`) builds the path from it, not from `__file__`.

The other modules there are shared by packages at different levels:

- `redact.py` strips secrets, email addresses and home directories from text, for bug reports and for the hook signals that leave a target.
- `usage.py` reads token usage from transcripts and estimates its cost.
- `hook_signals.py` turns hook payloads into progress signals and the harness version.
- `version.py` names the devbox release this code belongs to.

## What may import what

The packages form layers. A package imports only the packages below it:

`cli` → `gateway` → `remote` → `runtime` → `install` → `ci` → `messaging` → `widgets` → `secrets` → `agents` → `store`

```mermaid
graph TD
  cli --> remote & runtime & install & messaging & widgets & secrets & agents & store
  gateway --> runtime & install & ci & messaging & widgets & secrets & agents & store
  remote --> runtime & install & messaging & secrets & agents & store
  runtime --> install & ci & messaging & widgets & secrets & agents & store
  install --> messaging & secrets & store
  ci --> messaging & widgets & secrets & store
  messaging --> widgets & agents & store
  widgets --> store
  secrets --> store
  agents --> store
```

There are no cycles between packages. The modules directly in `app/devbox/` sit below all of them and import no package. `tests/repo/test_layers.py` checks both rules.

## Launchers

Hooks in users' agent settings, MCP entries, launchd, wrapper scripts, ttyd and older installers run files in `app/` by path. Each of those paths is a small launcher that runs its module from the package: `server.py`, `cli.py`, `mcp_server.py`, `terminal.py`, `devbox-status`, `remote.py`, `bootstrap.py`, `native_install.py` and `release_gate.py`. `remote_install.py` is a self-contained program that the gateway sends to a target. See [Layout: launchers](layout.md#launchers-paths-that-must-not-move).

## The remote helper bundle

What runs on a target is the subset of the package listed in `BUNDLE_APP_FILES` (`app/devbox/install/bootstrap.py`), plus the launchers, the plugin and skills, and the zellij config. Anything the CLI, the MCP server or `devbox-status` imports must be in that list, and must run on Python 3.10. When a target's helper reports a different release or bundle hash, the gateway reinstalls it only for an environment with `auto_bootstrap: true` (default `false`, because bootstrap writes hook settings into the target's home). Otherwise it logs the mismatch and connects to the existing helper, until someone runs `devbox env bootstrap` ([Hooks and bootstrap](../reference/configuration.md#hooks-and-bootstrap)).

## Web UI

`app/web/` holds the dashboard pages and their scripts (`pages/`), the component framework (`ui/`, see [Dashboard UI](ui.md)), the PM workspace's modules (`pm-workspace/`), the sidebar widgets (`widgets/`) and vendored libraries (`vendor/`). The gateway serves it under `/static/` with release-tagged URLs and an import map.

## Tests

- `tests/unit/<package>/`: the Python unit tests, one folder per package.
- `tests/repo/`: tests of files outside `app/` (installers, scripts, compose, `bin/`) and of the launchers.
- `tests/smoke/`: checks run against a live install.
- `tests/web/`: the JS tests (`node --test`), with the component snapshots in `tests/web/ui/__snapshots__/`.

`pytest tests`, `node --test 'tests/web/**/*.test.{cjs,mjs}'` and `scripts/check_skills.py` run in CI.
