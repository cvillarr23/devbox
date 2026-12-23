# devbox

The devbox Python package. Each subpackage owns one area, and imports only the subpackages below it in this order:

`cli` → `gateway` → `remote` → `runtime` → `install` → `ci` → `messaging` → `widgets` → `secrets` → `store` ⇄ `agents`

Modules are imported by their full name, for example `from devbox.secrets import vault_token`. `app/` is the only `sys.path` entry. The files that outside configuration runs by path (`app/server.py`, `app/cli.py`, `app/devbox-status`, ...) stay at `app/` as launchers.

The package is being moved here one subpackage at a time. Until a subpackage's move lands, its modules are still flat in `app/`. See [docs/design/layout.md](../../docs/design/layout.md) for the target layout and the move plan.
