# Agent guide

Read this before you write code, and again before `gh pr ready`. Each item below is a bug class that Copilot review caught more than once in this repo. The cited PRs and failure scenarios are in `.github/copilot-instructions.md` and `.github/instructions/`.

## Where things are

- Architecture (processes, packages, what may import what): [docs/design/architecture.md](docs/design/architecture.md). Every doc: [docs/README.md](docs/README.md).
- Layout and package boundaries: [docs/design/layout.md](docs/design/layout.md). Each package's `README.md` says what lives there and what it may import.
- Session runtime: [docs/design/session-runtime.md](docs/design/session-runtime.md).
- Dashboard UI, components, tokens and the registry: [docs/design/ui.md](docs/design/ui.md).
- PM workspace: [docs/design/pm-workspace.md](docs/design/pm-workspace.md).

## Before coding

- **Agent-side imports.** Will a remote helper import the new module? That covers the CLI, the MCP server and anything they import. If so, add it to `BUNDLE_APP_FILES` in `app/devbox/install/bootstrap.py`.
- **New skills.** A new skill under `plugins/devbox/skills/` goes in `SKILLS` in `app/devbox/install/bootstrap.py` too. Otherwise Codex never gets it. It also goes in `BUNDLED_SKILLS` in `app/devbox/store/telemetry_catalog.py`, or telemetry counts it as `other`.
- **Gateway settings on remote targets.** A setting the remote side needs must be forwarded in the request. Helper code must run on Python 3.10.
- **New request semantics.** Changing what an existing request means needs a new helper capability.
- **Retargeted environments.** Work on a session uses the target recorded on that session, not the environment's current config.
- **Versions on writes.** A write built from an earlier read sends `base_v`, `base_rev` or `base_version`.
- **Check-then-act across an await.** A server-side check-then-act runs under `rt.lock`.
- **Kill paths.** Finish local cleanup before any remote or best-effort step. A failure or timeout in a best-effort step must not abort the kill.
- **Event loop work.** Avoid serial remote awaits in `Runtime.poll`, and avoid per-node synchronous reads in handlers. Bound concurrency and total time.

## Web UI

- **Stale responses.** Every async load guards against superseded responses with a ticket or the highest `rev`. That includes refreshes after writes and on scope changes.
- **Fold and teardown.** Folding or disposing a widget stops polls, retries and queued callbacks.
- **Network failures.** `ctx.api()` rejects on network failure. Catch it, show the error, re-enable the control and keep a retry.
- **Shared components.** Use the shared components and tokens. Render overridable components through `registry.get`.
- **Phone width.** Check at 380px: no overflow, and tab and `inert` state stay right.
- **Accessibility.** Controls have accessible names. Nested controls in a clickable row don't trigger the row.

## Before `gh pr ready`

- Run the tests:

  ```sh
  .venv/bin/python -m pytest tests
  node --test 'tests/web/**/*.test.{cjs,mjs}'
  python scripts/check_skills.py
  node scripts/format_web.mjs --check   # npm ci first; --write formats app/web, tests/web, desktop/app/ui and desktop/scripts
  ```

- **Regression tests.** A regression test fails on the old code. Tests never touch the real `~/.config/devbox`, the real `DEVBOX_SOCKET` or fixed paths on shared servers.
- **Partial failures.** Every failure path leaves state you can explain. A partial multi-session write names what committed.
- **Docs and skills.** Docs, skills and user-facing strings match what the code does.
- **GitHub refs.** Compare GitHub refs case-insensitively. Bind to session UIDs, not names, wherever a name can be reused.
- **Release label.** Give the PR one of `release:minor` (a new feature, setting, command or API field; a breaking change in 0.x), `release:patch` (a fix or internal change that ships), `release:major` (a breaking change from 1.0), or `release:skip` (only docs, tests, CI, or `desktop/`). The "Release label" check requires it once the PR is ready; see [`docs/operations/README.md`](docs/operations/README.md), "Releasing".
- **Copilot replies.** Answer each Copilot comment: fix it, or reply with the trade-off. An answered trade-off doesn't need a second reply.
