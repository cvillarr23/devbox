# devbox.messaging

How sessions and agents talk to each other:

- `messages`: messages between sessions (`devbox msg`), the message envelope, urgency and delivery into panes.
- `adapters`: one delivery adapter per harness (Claude, Codex, Pi, CLI only): the channels it has, its boundaries, and the envelope rendered for each ([Delivery](../../../docs/reference/hooks.md#delivery)).
- `message_router`: routes messages and events to the sessions that should see them.
- `hook_context`: what `devbox-status hook` injects about a session's state (hand-off status, Needs-me items).

The widget store and the widgets' operations are in [`devbox.widgets`](../widgets/README.md). The PR watcher and CI waits are in [`devbox.ci`](../ci/README.md).

**May import:** `devbox.widgets`, `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)).

**Remote helper bundle:** `messages`, `adapters` and `hook_context` ship to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/messaging/`: `test_adapters.py` (with `fake_agent.py`, a scripted harness that replays hook payloads through `devbox-status hook`), `test_devbox_msg.py`, `test_hook_context.py`, `test_message_router.py`, `test_messages.py`.

**Docs:** [Message urgency](../../../docs/guide/messaging.md#message-urgency).
