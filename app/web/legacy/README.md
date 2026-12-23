# app/web/legacy

Shared classic scripts from before the component framework: no `import`, no `devbox/ui`. They set globals such as `window.devboxMembership` that pages read, and the node tests load them with `require`.

This folder is the migration backlog. When a `ui/` component or model replaces a script, delete it here and drop its `<script>` tags. Keep its entry in `MOVED_STATIC` (`app/devbox/gateway/server.py`) only while pages from before the move can still be open.

New code goes in `ui/` or `pages/`, not here.

**Tests:** `tests/web/legacy/`.
