# devbox.cli

Process entry points, the top layer:

- `cli`: the `devbox`, `devbox-msg`, `devbox-notes`, `devbox-open` and `devbox-session` commands. It talks to the gateway's control socket, or queues requests through the remote helper when `DEVBOX_REMOTE` is set or the socket is absent.
- `mcp_server`: the stdio MCP server. A thin typed layer over `cli`, so every tool calls the same function as the CLI.
- `devbox_status`: `devbox-status hook`, run from every agent hook. It records agent state and injects hook context.
- `devbox_notes`: the standalone `devbox-notes` script (the commands go through `cli` instead).
- `terminal`: what ttyd runs for each session's terminal. It attaches to a local zellij or to the remote helper over the target's transport.

Each one runs through a launcher at `app/` with its old name: `cli.py`, `mcp_server.py`, `devbox-status`, `devbox-notes`, `terminal.py`. Hooks, MCP entries, wrappers and ttyd call them by those names. `app/cli.py` also re-exports `cli` when imported, for MCP servers started before a helper upgrade. See [the layout doc](../../../docs/design/layout.md#launchers-paths-that-must-not-move).

**May import:** every package (see [the package README](../README.md)). Nothing imports `devbox.cli` except the tests and `mcp_server` (which imports `cli`).

**Remote helper bundle:** `cli`, `mcp_server` and `devbox_status` ship to SSH targets with their launchers. `scripts/check_skills.py` reads `cli.py` and `mcp_server.py` here to check the skills' commands and tools.

**Tests:** `tests/test_cli.py`, `tests/test_check_skills.py`, `tests/test_launchers.py`, and `app/tests/test_mcp_server.py`, `test_devbox_msg.py`, `test_devbox_status.py`, `test_devbox_notes.py`, `test_current_session.py`, `test_terminal.py`. They move to `tests/unit/cli/` and `tests/repo/` with the test move.

**Docs:** [Configuration: MCP server](../../../docs/configuration.md#mcp-server), [Current-session detection](../../../docs/configuration.md#current-session-detection), [Hooks and bootstrap](../../../docs/configuration.md#hooks-and-bootstrap), [Validation](../../../docs/validation.md).
