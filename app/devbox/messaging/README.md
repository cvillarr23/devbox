# devbox.messaging

How sessions, agents and the dashboard talk to each other:

- `messages`: messages between sessions (`devbox msg`), urgency and delivery into panes.
- `message_router`: routes messages and events to the sessions that should see them.
- `pr_watcher`: polls GitHub for the sessions' PRs and turns changes into events and messages.
- `widgets`: the sidebar widget store, with its registry, records and log.
- `needs`: the "needs me" widget's operations.
- `journal`: the activity journal widget's operations.
- `board`: a work manager's board (`devbox board`): its efforts built from the tree and widgets, and the order and dependency writes.

**May import:** `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)).

**Remote helper bundle:** `messages`, `widgets`, `needs`, `journal` and `board` ship to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `app/tests/test_messages.py`, `test_devbox_msg.py`, `test_message_router.py`, `test_pr_watcher.py`, `test_widgets.py`, `test_widget_api.py`, `test_needs.py`, `test_journal.py`, `test_board.py`, plus `needs.test.cjs` and `pr-badge.test.cjs` (which reads `pr_watcher.py`). They move to `tests/unit/messaging/` and `tests/web/` with the test moves.

**Docs:** [Configuration: session widget state](../../../docs/configuration.md#session-widget-state), [Message urgency](../../../docs/configuration.md#message-urgency), [Operations: PR event notifications](../../../docs/operations.md#pr-event-notifications).
