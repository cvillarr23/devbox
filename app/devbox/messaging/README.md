# devbox.messaging

How sessions, agents and the dashboard talk to each other:

- `messages`: messages between sessions (`devbox msg`), urgency and delivery into panes.
- `message_router`: routes messages and events to the sessions that should see them.
- `pr_watcher`: polls GitHub for the sessions' PRs and turns changes into events and messages.
- `ci_waits`: CI waits an agent handed to devbox (`devbox wait-ci`), which `pr_watcher` ends when the CI finishes.
- `widgets`: the sidebar widget store, with its registry, records and log.
- `needs`: the "needs me" widget's operations.
- `journal`: the activity journal widget's operations.
- `journal_import`: `devbox journal import`, which turns a session's notes.md hand-offs into journal entries and Needs-me items.
- `todo`: `devbox todo` and the `todo_*` MCP tools, an agent's plan and progress on the `todo` widget.
- `hook_context`: what `devbox-status hook` injects about a session's state (hand-off status, Needs-me items).
- `board`: a work manager's board (`devbox board`): its efforts built from the tree and widgets, and the order and dependency writes.

**May import:** `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)).

**Remote helper bundle:** `messages`, `widgets`, `needs`, `todo`, `journal`, `journal_import`, `hook_context` and `board` ship to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/messaging/`: `test_board.py`, `test_devbox_msg.py`, `test_journal.py`, `test_journal_import.py`, `test_message_router.py`, `test_messages.py`, `test_needs.py`, `test_pr_watcher.py`, `test_todo.py`, `test_widgets.py`. JS: `app/tests/needs.test.cjs`, `app/tests/pr-badge.test.cjs` (moving to `tests/web/` with the web move).

**Docs:** [Configuration: session widget state](../../../docs/guide/session-widgets.md#session-widget-state), [Message urgency](../../../docs/guide/messaging.md#message-urgency), [Operations: PR event notifications](../../../docs/operations/README.md#pr-event-notifications).
