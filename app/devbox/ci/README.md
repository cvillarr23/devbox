# devbox.ci

PRs and CI, as the gateway follows them:

- `pr_watcher`: polls GitHub for the sessions' PRs and turns changes into events, messages and journal entries.
- `ci_waits`: CI waits an agent handed to devbox (`devbox wait-ci`), which `pr_watcher` ends when the CI finishes.
- `pr_events`: one `gh event listen --follow` per PR an agent waits on; its events and attaches mark the PR due, so `wait_cycle` reads it at once and skips its poll while the stream is attached.
- `github_health`: whether the gateway can read GitHub right now, per channel (`api`: the watcher's `gh api` reads; `push`: the `pr_events` streams), as its gh calls found it. `wait-ci` refuses waits while it says gh is logged out or missing; doctor and Settings → GitHub show it.

**May import:** `devbox.messaging`, `devbox.widgets`, `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)).

**Remote helper bundle:** not bundled. Only the gateway's runtime imports this package.

**Tests:** `tests/unit/ci/test_pr_watcher.py`, `tests/unit/ci/test_pr_events.py` and `tests/unit/ci/test_github_health.py`. The CI waits are also covered through the runtime and the CLI in `tests/unit/runtime/test_wait.py` and `tests/unit/cli/test_mcp_server.py`.

**Docs:** [Operations: PR event notifications](../../../docs/operations/README.md#pr-event-notifications).
