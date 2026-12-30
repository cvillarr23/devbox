# Design: repository layout

Status: all moves done, including round 2 (subfolders for the folders round 1 left flat). The `MOVED_STATIC` aliases and the docs stubs go once nothing still uses the old paths.

This document sets the target layout for the code, tests and docs, and the order of the PRs that move files there. The moves are mechanical: `git mv` plus import and path fixes, with no behaviour change.

## Problem

Most of the repo sits in a few flat folders:

- `app/` has 53 modules side by side: the gateway, the session runtime, the store, the CLI, the MCP server, messaging, the remote helper, installers and settings.
- There are two test roots, `app/tests/` (68 files) and `tests/` (27), and the split between them is unclear.
- `app/web/` mixes pages, page scripts, legacy shared scripts, the component framework and vendored code.
- `docs/reference/configuration.md` is 627 lines and mixes the settings reference with feature guides.

A reader can't tell from the tree what a module belongs to or what it may depend on. That makes the code harder to separate, design, maintain and document.

## Python: one `devbox` package

The code moves into a single package, `app/devbox/`, with one subpackage per area. Modules are imported by their full name:

```python
from devbox.store import devbox_store as store
from devbox.messaging import messages
```

`app/` stays the only `sys.path` entry, as it is today. A single top-level name avoids shadowing installed packages: top-level `mcp`, `runtime` or `settings` packages could collide with PyPI names.

Module names stay the same as in the flat layout, so a move shows up as a pure rename in `git log --follow`. Renaming them afterwards (for example `devbox_store` → `store.sessions`) was considered and declined: it only improves a name, `devbox_store` alone is imported by about a hundred files, and a helper process started before an upgrade could load a module under both names.

### Packages

| Package | Responsibility | Modules |
|---|---|---|
| `store` | Persistent state and configuration: sessions, user config, the settings registry, environments, work items, the event log, migrations | `devbox_store` `environments` `user_config` `settings_registry` `work_items` `events` `migrate_sessions` |
| `agents` | Knowledge of Claude, Codex and Pi processes and panes: harness descriptions, normalized lifecycle events, finding agents, the state their hooks or extension report, Pi install/model checks, the Codex daemon, prompt detection and answers, pane input | `harnesses` `lifecycle` `agent_state` `agent_process` `proc_info` `codex_daemon` `pi_install` `pi_models` `pi_extension.js` `pane_input` `prompt_templates` `prompt_answer` `current_session` `session_details` |
| `secrets` | OpenBao/Vault and GitHub logins, tokens, elevation and the loopback OIDC relay | `auth_relay` `bao_login` `gh_login` `gh_targets` `gh_token` `bao_elevate` `service_login` `vault_token` `ssh_elevated` `secrets_config` |
| `ci` | The PR watcher and CI waits (round 2, from `messaging`) | `pr_watcher` `ci_waits` |
| `messaging` | Messages between sessions, routing, hook context | `messages` `message_router` `hook_context` |
| `widgets` | Widget state and the widgets' operations: needs, todo, journal, board (round 2, from `messaging`) | `widgets` `needs` `todo` `journal` `journal_import` `board` |
| `install` | Agent hooks and MCP registration, the native macOS install, home setup, diagnostics, bug reports, releases and updates | `bootstrap` `native_install` `home_setup` `diagnostics` `report` `release` `release_gate` `updates` |
| `runtime` | Running sessions: start, spawn, kill, the status hub, attention, notifications, the browser and the clipboard | `runtime` `spawn` `status_hub` `attention` `notify` `browser` `clipboard` |
| `remote` | The helper that runs sessions on an SSH target, and its installer | `remote` (`remote_install` stays at `app/`, see Launchers) |
| `gateway` | The HTTP and WebSocket server and access auth | `server` `access_auth` (`report` moved to `install`, so the helper bundle can carry it; `redact` moved to `devbox/redact.py`, beside `paths.py`, so the hook side can use it) |
| `cli` | Process entry points: the `devbox` CLI, the MCP server, the ttyd terminal entry, and the agent status hook | `cli` `mcp_server` `terminal` `devbox_status` (from the hyphenated `app/devbox-status`, which stays as a launcher) |

Three modules moved to a different package than the first sketch suggested, because each one removes a package cycle:

- `environments` goes to `store`. It imports only `devbox_store` and `settings_registry`, and the store, install and messaging packages all read it.
- `auth_relay` goes to `secrets`. It imports only the store, and `bao_login` is its main caller.
- `terminal` goes to `cli`. It is a process entry point that ttyd runs, and it imports both `spawn` and `remote`.

### Dependency graph

Package-level imports, from an AST scan of every `import` in `app/`:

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

The packages form layers. Each one imports only the packages below it:

`cli` → `gateway` → `remote` → `runtime` → `install` → `ci` → `messaging` → `widgets` → `secrets` → `agents` → `store`

There are no cycles between packages, and `tests/repo/test_layers.py` fails on a new one. The modules directly in `app/devbox/` (`paths`, `redact`, `usage`, `hook_signals`, `version`) sit below every package and import none.

The first moves left `store` ⇄ `agents`, because `devbox_store` also described each session's agent. That code is now `agents.agent_state`, which reads the store; `usage` and `hook_signals` moved below both, since the store's statistics and settings use them. `store` also imported `install.release` for the version, which is now `devbox.version`.

`devbox-notes` is a command of `cli.py`, which `bin/devbox-notes` and the native wrappers run. The standalone `app/devbox-notes` script that no wrapper ran is gone.

`terminal.py` no longer imports `remote`, which it never used.

### Launchers: paths that must not move

Some paths outside the image name files in `app/` directly: users' agent settings, launchd plists, wrapper scripts and older installers. Each of those paths keeps a small launcher at `app/` (and at the root of the remote helper bundle). The launcher puts `app/` on `sys.path` and runs the module with `runpy.run_module('devbox.<pkg>.<module>', run_name='__main__')`. That runs each module's existing `if __name__ == '__main__'` block unchanged: `asyncio.run(main())` in `server`, `serve()` on stdio in `mcp_server`, `sys.exit(main())` in `native_install`. A hyphenated script can't be imported, so its code moves to an underscore name (`devbox/cli/devbox_status.py`) and the hyphenated launcher stays at `app/`:

| Launcher | Pinned by |
|---|---|
| `app/server.py` | `bin/entrypoint`, the launchd `ProgramArguments` written by `native_install`, `tests/smoke/work_check.py` (`pgrep -f app/server.py`), the `macos.yaml` broken-gateway test |
| `app/cli.py` | `bin/devbox`, `bin/devbox-msg`, `bin/devbox-notes`, `bin/devbox-session`, the native wrappers (`native_install.CLIS`), the remote helper's `bin/` wrappers written by `remote_install.py`, `scripts/check_skills.py` |
| `app/mcp_server.py` | `bin/devbox-mcp`, and the MCP entries in `~/.claude.json` and `~/.codex/config.toml`, which run `agent-entry mcp_server.py` |
| `app/devbox-status` | the agent hooks in users' settings, which run `agent-entry devbox-status` or `<root>/devbox-status`, `diagnostics`, `bootstrap.default_install`, `tests/smoke/worker_smoke.py` |
| `app/terminal.py` | `runtime` starts ttyd with it for every session terminal |
| `app/remote.py` | `environments.helper_command`, which runs `$HOME/.local/share/devbox/remote.py` on the target, including the version check that decides whether to reinstall the helper |
| `app/native_install.py` | `scripts/install-macos.sh` (`[ -f "$dest/app/native_install.py" ]`, `current/app/native_install.py install|uninstall`), including older copies of the script |
| `app/bootstrap.py` | users undoing bootstrap on a target with `python3 ~/.local/share/devbox/bootstrap.py --remove` ([configuration](../reference/configuration.md#hooks-and-bootstrap), [Mac target](../install/mac-target.md)), the `macos.yaml` uninstall step |
| `app/release_gate.py` | the release-gate Jobs, which run `python -m release_gate` with `workingDir: /opt/devbox/app` (`deploy/kubernetes/components/release-gate/jobs.yaml`), and deployments that pin those manifests separately from the image |
| `app/remote_install.py` | `bootstrap.bootstrap()`, which reads it as text and runs it on the target with `python3 -c`, `bin/worker-entrypoint`, the `macos.yaml` bundle smoke |

The `remote.py` and `bootstrap.py` launchers also re-export their module when imported, because a helper process started before an upgrade keeps its old code. That code still imports them by their old names: `cli.py` calls `remote.queue_request`, and `diagnostics.py` calls `bootstrap.managed_link`.

`agent-entry` dispatches on a file name in whichever install started the session (`$DEVBOX_APP_DIR/$tool`). A session started by an older gateway can therefore run the newer install's file, and the reverse. The launcher names keep that working across versions.

`remote_install.py` is the exception: it is not a launcher but the program itself, because `bootstrap.bootstrap()` sends its text over SSH. It belongs to the `remote` package but stays a self-contained file at `app/remote_install.py`.

Internal entry points that nothing outside the image pins (`clipboard.py`, `home_setup.py`) get no launcher. Their callers in `bin/` switch to `python3 -P -m devbox.<pkg>.<module>` with `PYTHONPATH` set to `app/`; `-P` keeps a `devbox/` in the working directory from shadowing the package. `terminal.py` keeps a launcher after all: ttyd runs it with the gateway's environment, which has no `PYTHONPATH`, so `-m` would need logic changes in `runtime`.

The `cli.py` launcher also re-exports its module, because `mcp_server` imports `cli` inside every tool, and an MCP server started before a helper upgrade still does that by the old name.

### Other path pins and how each survives

- **`ROOT = Path(__file__).resolve().parent`** in `bootstrap`, `diagnostics`, `server`, `remote`, `spawn` and `runtime`, `HERE` in `release` and `INSTALLER` in `updates`. These become one `devbox/paths.py` with `APP_ROOT` (the `app/` directory), so every `ROOT / 'web'`, `ROOT / 'devbox-status'`, `ROOT / 'zellij.kdl'`, `ROOT / 'layout.kdl'` and `ROOT / 'bin'` resolves as it does today.
- **The remote helper bundle**, `bootstrap.BUNDLE_APP_FILES`: the flat list of 27 file names becomes package paths (`devbox/store/devbox_store.py`, ...) plus each package's `__init__.py` and the launchers at the bundle root. `remote_install.py` imports `devbox.install.bootstrap` instead of `bootstrap`. The bundle hash changes, so every target's helper is reinstalled on next use, which is the existing upgrade path.
- **The Dockerfile** `PYTHONPATH=/opt/devbox/app … from bootstrap import install_hooks` becomes `from devbox.install.bootstrap import install_hooks`. `install_hooks` is still passed `/opt/devbox/app`, the launcher root.
- **Static routes**: `server.WEB`, the `/static/` rewrite, `web/ui/importmap.json` and the `/static/...` URLs in the HTML pages change in the web PR only.
- **CI**:
  - `ci.yaml`: `pytest app/tests tests` and `node --test 'app/tests/**/*.test.{cjs,mjs}'`.
  - `macos.yaml`: the `app/**` path filters, `pytest`/`node` paths and the bundle smoke (`sys.path.insert(0, "app"); import bootstrap`).
  - `ui-screenshots.yaml`: the `app/web/**` filter.
- **Tests**:
  - `tests/conftest.py` inserts `app/` into `sys.path`, and becomes the single `tests/conftest.py` for both roots.
  - `tests/mac_target_smoke.py`, `tests/msg_check.py` and the other smoke scripts run directly, not under pytest, so `conftest.py` doesn't apply to them. Each keeps its own `sys.path` insert or `app` path, adjusted for the extra directory level (`parents[2]`) when it moves to `tests/smoke/`.
  - `tests/test_check_skills.py` and `scripts/check_skills.py` read `app/cli.py` and `app/mcp_server.py`, and switch to the module paths.
  - `app/tests/test_clipboard.py` runs `app/clipboard.py` as a script, and `app/tests/test_terminal.py` runs `runtime.ROOT / 'terminal.py'`. Neither file keeps a launcher, so both tests switch to `python -m devbox.runtime.clipboard` and `python -m devbox.cli.terminal`, in the PR that moves the module.
  - The JS tests read `app/web/...` files by relative path.
- **Docs and skills**: `README.md` (test commands, `app/web/vendor/driftty`, `app/build-driftty.sh`), `docs/design/ui.md`, `docs/guide/usage.md`, `docs/install/mac-target.md` and the `devbox-journal` skill's `node --test app/tests/*.test.cjs` example.

## Tests: one `tests/` root

```
tests/
  conftest.py        # app/ on sys.path, the state fixture (the repo-root conftest.py scrubs DEVBOX_* env)
  unit/
    agents/ store/ secrets/ widgets/ messaging/ ci/ install/
    runtime/ remote/ gateway/ cli/
  web/               # node --test, in the same folders as app/web/
    pages/           # tests of app/web/pages/
    ui/              # _load.mjs, the catalog snapshot test and __snapshots__/, then
                     # base/ containers/ theme/ widgets/ session/ terminal/ app/ as in app/web/ui/
  repo/              # files outside app/: Dockerfile, compose, bin/, config/,
                     # scripts/ (installers, release, backup, check_skills)
  smoke/             # *_smoke.py and *_check.py scripts, work/
  fixtures/          # hooks/, usage/ and the PR-watcher fixtures (from app/tests/fixtures)
```

Where a test goes:

- A test of one module goes in `unit/<that module's package>/`. For example, `test_devbox_store.py` goes in `unit/store/` and `test_bootstrap.py` in `unit/install/`.
- A test that spans packages goes with the package of the entry point it drives. `test_dashboard.py` and `test_widget_api.py` drive the server, so they go in `unit/gateway/`.
- A test of a file outside `app/` goes in `repo/`.
- A JS test goes in the `tests/web/` folder that matches its file's folder under `app/web/`. A widget's tests sit flat in `tests/web/ui/widgets/`, not one folder per widget.
- A script that CI or a person runs against a live install, rather than through pytest collection, goes in `smoke/`. Its own unit test (`test_msg_check.py`) sits beside it.
- A fixture that tests in more than one package use goes in `tests/unit/conftest.py` (the gateway's `dashboard` client). A test file can import from a sibling in its own directory, but not from another package's directory: pytest only puts a test file's own directory on the path.
- A test of a launcher at `app/` goes in `repo/` (`test_launchers.py`, which reuses `test_worker_entrypoint.py`'s installed-helper fixture).

CI runs `pytest tests` and `node --test 'tests/web/**/*.test.{cjs,mjs}'`.

## Web: `pages/` and the ui/ modules that replaced `legacy/`

```
app/web/
  pages/         index.html home.js            the sessions page
                 view.html view.js panes.js widget-host.js   a session's view, its panes and widget host
                 settings/      settings.html settings.js settings-api.js settings-sections.js
                                settings-environments.js settings-updates.js
                                settings-providers.js settings-providers-model.js
                 graph/         graph.html graph.js     the session graph
                 history/       history.html history.js ended sessions
                 stats/         stats.html stats.js     usage, cost and reliability
                 catalog/       catalog.html catalog.js /dev/components
  pm-workspace/  the PM workspace's ES modules (a feature tree, like widgets/)
  ui/            component framework: index.js and importmap.json at the top, then
                 base/ containers/ theme/ widgets/<widget>/ session/ terminal/ app/ fixtures/
  widgets/       sidebar widgets, loaded by name
  vendor/        vendored libraries
  workspace.js   shim for pages opened before pm-workspace/ existed; stays at its path
```

`pages/` holds each HTML page with its own scripts. `legacy/` held the shared classic scripts from before the framework (no `import`, globals such as `window.devboxCards`). #536 made each one an ES module in `ui/`: the models and membership in `ui/session/` (`workspace-model`, `cards-model` from `session-cards`, `home-model`, `usage-model` from `usage-chip`, `membership`), the session page's terminal side in `ui/terminal/` (`typing-lease`, `client-mode`, `browser-clipboard`, `browser-panel`), and the page chrome in `ui/app/` (`report-dialog`, `update-banner`). The folder is gone.

`server.page()` reads pages from `pages/`. A page opened before the move can still load scripts lazily by their old flat paths (PM view loads `workspace-model.js`, `membership.js`, `home-model.js` and `widget-host.js`), so `server.MOVED_STATIC` lists every old flat path and every old `legacy/` path, and `static()` redirects it to the new one, keeping any release tag. A redirect rather than serving the file there, because an ES module such as `widget-host.js` resolves its relative imports against its own URL. The table goes away, like the docs stubs, once no page from before the move can still be open.

## Desktop app: `desktop/`

`desktop/` is a Cargo workspace for [Devbox Desktop](desktop-app.md), with its own workflows; it draws with `app/web/ui`, copied in by `desktop/scripts/build-ui.mjs` ([README](../../desktop/README.md)).

## Docs: by audience

```
docs/
  README.md        # index: one line per page
  guide/           # using devbox: session widgets, messaging, work items and CI waits,
                   # the PM workspace and digest, secrets and logins, updates,
                   # push notifications, usage, cheap restarts
  install/         # macos-native, mac-target, work-machine, host-chrome
                   # (the container quickstarts stay in the README)
  reference/       # configuration.md: environment variables and settings, mounts,
                   # hooks and bootstrap, skills plugin, MCP server, the Settings page,
                   # acting as the user, network, proxy, token port, runtime profiles,
                   # agent versions
  operations/      # README.md (storage, backup and restore, upgrades, two-pod deployment,
                   # releasing, release gate, PR event notifications), validation.md
  design/          # architecture.md (module map), layout.md, session-runtime.md,
                   # pm-workspace.md, ui.md
  configuration.md # stub: the old headings, each linking to its new page
  operations.md    # one-line stub pointing to operations/README.md
  host-chrome.md   # one-line stub pointing to install/host-chrome.md
```

`configuration.md` was split section by section, with every heading kept, so anchors only changed file: settings sections went to `reference/configuration.md`, feature sections to one `guide/` page per feature. The stub keeps the old headings, so an old link lands on a pointer instead of a 404. `operations.md` and `host-chrome.md` also keep a one-line stub at the old path. These two and `configuration.md` stay because the project site and homelab-deployment still point to them; each can go once nothing outside the repo does. Every link in the repo was rewritten, and `test_every_registry_env_var_is_documented` reads the reference and the guide.

`design/architecture.md` is a short page with the processes, the package table and the dependency graph, kept in step with the tree. The README and `AGENTS.md` link to it.

## Move plan

Each step is one PR containing only `git mv` plus import and path fixes, with no logic changes. The PRs are stacked. Each one lands when no open PR touches the same files (check with `gh pr list` and `gh pr diff <n> --name-only`), so in-flight work isn't broken.

1. **Done (#449).** **Scaffold and `secrets/`.** Add `app/devbox/__init__.py` and `devbox/paths.py`, and move the leaf package `secrets/`. Imports of moved modules elsewhere in `app/` are updated in the same PR.
2. **Done (#450).** **`store/` and `agents/`** together, because of their cycle.
3. **Done (#457, and #491 for `ci_waits`).** **`messaging/`.**
4. **Done (#465).** **`install/` and `remote/`**, with the bundle list, the Dockerfile line and the launchers `native_install.py`, `remote.py` and `remote_install.py`. Verify the helper installs and runs on an SSH target, and that `install-macos.sh` upgrades a native install.
5. **Done (#468).** **`runtime/` and `gateway/`**, with the `server.py` launcher and the `python3 -m` callers for `clipboard` and `home_setup`.
6. **Done (#490).** **`cli/`**, with the `cli.py`, `mcp_server.py` and `devbox-status` launchers. `terminal` kept a launcher too (see Launchers).
7. **Done (#493).** **Python tests** to `tests/unit/<pkg>/`, `tests/repo/`, `tests/smoke/` and `tests/fixtures/`, with CI paths.
8. **Done.** **Web**: `web/pages/`, `web/legacy/`, the JS tests to `tests/web/`, static routes and the `ui-screenshots.yaml` filter.
9. **Done.** **Docs**: the split above, `docs/README.md`, `design/architecture.md`, and a README link.

Round 2 splits the folders that round 1 left flat, so no folder under `app/` or `tests/` holds more than about 15 files (snapshot and fixture folders aside). The same rules apply: one area per stacked PR, moves only.

1. **`app/web/ui/`** into `base/` (primitives), `containers/` (components that hold others), `theme/` (tokens, `base.css`, `boot.js`, the theme and terminal models), `widgets/` (the registry, `legacy-widget.js` and one folder per widget with its view, model and panel) and `session/` (session actions, new session, the graph and the work, layout and pane-layout models). `index.js`, `importmap.json` and `fixtures/` stay at the top, so `devbox/ui` doesn't change. `MOVED_STATIC` gets every old `ui/<file>` path: `view.js` loads `session-actions.js` lazily.
2. **`app/web/pages/`**: `settings/`, `graph/` and `catalog/` hold those pages and their scripts. The session page (`view.html`, `view.js`, `panes.js`, `widget-host.js`) and the home page stay at the top, and so do the URLs that `view.js` loads lazily. `server.page()` takes the page's path under `pages/`. `MOVED_STATIC` maps both the round-1 flat paths and the `pages/<file>` paths straight to the new ones.
3. **`tests/web/`** into the same folders as `app/web/`: `legacy/`, `pages/` and `ui/<area>/`. The CI glob `tests/web/**/*.test.{cjs,mjs}` already matches the subfolders.
4. **`app/devbox/messaging/`** into three packages. `widgets/` takes the widget store and the widgets' operations (`widgets`, `needs`, `todo`, `journal`, `journal_import`, `board`), and `ci/` takes `pr_watcher` and `ci_waits`. `messaging/` keeps `messages`, `message_router` and `hook_context`. Their tests move to `tests/unit/widgets/` and `tests/unit/ci/`. The new layers are `install` → `ci` → `messaging` → `widgets` → `secrets`. `BUNDLE_APP_FILES` lists the widget modules at their new paths and adds `devbox/widgets/__init__.py`. Nothing bundled imports `ci`. There are no re-export shims, the same as round 1.

Each move PR also adds a short `README.md` to every package or major directory it creates or moves (`app/devbox/<pkg>/`, `tests/unit/`, `tests/web/`, `app/web/pages/`, `docs/guide/`, ...). It says what lives there, which packages it may import (from the layer order above), and where its tests and docs are.

Each PR must:

- pass the full suite (`pytest`, `node --test`) and CI, including the macOS workflow;
- produce an image that builds and boots, and leave a native install that still installs and upgrades;
- leave a remote helper bundle that still installs and runs on an SSH target (steps 4–6);
- change no behaviour;
- update this document wherever the tree differs from it.
