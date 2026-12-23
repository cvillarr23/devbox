# devbox.widgets

The sidebar widgets' state and operations:

- `widgets`: the sidebar widget store, with its registry, records and log.
- `needs`: the "needs me" widget's operations.
- `journal`: the activity journal widget's operations.
- `journal_import`: `devbox journal import`, which turns a session's notes.md hand-offs into journal entries and Needs-me items.
- `todo`: `devbox todo` and the `todo_*` MCP tools, an agent's plan and progress on the `todo` widget.
- `board`: a work manager's board (`devbox board`): its efforts built from the tree and widgets, and the order and dependency writes.

The dashboard side of these widgets is in `app/web/ui/widgets/`.

**May import:** `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)). Today it imports only `devbox.store`.

**Remote helper bundle:** every module here ships to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/widgets/`: `test_board.py`, `test_journal.py`, `test_journal_import.py`, `test_needs.py`, `test_todo.py`, `test_todo_mirror.py`, `test_widgets.py`.

**Docs:** [Session widgets: session widget state](../../../docs/guide/session-widgets.md#session-widget-state).
