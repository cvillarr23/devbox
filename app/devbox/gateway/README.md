# devbox.gateway

The HTTP and WebSocket server:

- `server`: the aiohttp app on one event loop. It serves the dashboard pages and `/static/` from `app/web/` (with the import map and release-tagged URLs), the HTTP API, and the Unix-socket API that the CLI and MCP server use.
- `viewers`: which viewers have each session's terminal and which are showing it, so a hidden page's terminal is closed only when another viewer shows the session, and an idle one goes view-only. Plain state; `server` owns the sockets.
- `terminal_relay`: one browser terminal's connection to ttyd, and its switch between the normal client and `zellij watch`.
- `watch_pacer`: holds a watcher's output to one drawing a second, keeping whatever a newer drawing doesn't write again. Plain bytes and a clock.
- `terminal_input`: tells typing and clicks from what a terminal sends by itself. Pure functions.
- `previews`: a session's listening ports, each proxied on a gateway port of its own, behind the access token.
- `access_auth`: the access policy (token, Cloudflare Access) in front of every route.

`app/server.py` is a launcher that runs `devbox.gateway.server`. `bin/entrypoint`, the native install's launchd job and `pgrep -f app/server.py` checks all name it.

**May import:** every package below it (`remote`, `runtime`, `install`, `ci`, `messaging`, `widgets`, `secrets`, `store`, `agents`), and nothing above (see [the package README](../README.md)). Nothing in the remote helper bundle imports the gateway.

**Tests:** `tests/unit/gateway/`: `test_access_auth.py`, `test_dashboard.py`, `test_previews.py`, `test_providers_api.py`, `test_public_url.py`, `test_stats_api.py` (also `devbox stats`), `test_terminal_input.py`, `test_terminal_relay.py`, `test_terminal_switch.py`, `test_token_port.py`, `test_uploads_api.py`, `test_viewers.py`, `test_viewers_api.py`, `test_widget_api.py`. JS: `tests/web/pages/settings-providers.test.mjs`.

**Docs:** [Configuration: network behavior](../../../docs/reference/configuration.md#network-behavior), [Token port](../../../docs/reference/configuration.md#token-port), [Acting as the user](../../../docs/reference/configuration.md#acting-as-the-user), [Model providers](../../../docs/reference/providers.md), [Design: UI](../../../docs/design/ui.md).

**Content-Security-Policy:** every HTML page the gateway builds carries one (`CSP_BASE` in `server.py`). Scripts load from this origin only; the few inline ones (the import map, the login form, vendored pages) are allowed by sha256 over their exact text, so a page gets no inline script of its own. Page config and appearance defaults arrive from `/page-config.js`, not an inline script. A page's `<style>` blocks are allowed by hash the same way; a `style` attribute in markup (including widget `innerHTML`) is blocked, so widgets use classes. The terminal clients under `/s/`, `/mobile/` and `/browser/` (ttyd, driftty, noVNC) set inline styles at run time, so only their pages keep `'unsafe-inline'` for styles. Setting styles from script (`el.style.x`, Preact's `style` prop) is not affected.
