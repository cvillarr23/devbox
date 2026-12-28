# devbox

The devbox Python package. Each subpackage owns one area, and imports only the subpackages below it in this order:

`cli` → `gateway` → `remote` → `runtime` → `install` → `ci` → `messaging` → `widgets` → `secrets` → `agents` → `store`

Modules are imported by their full name, for example `from devbox.secrets import vault_token`. `app/` is the only `sys.path` entry. The files that outside configuration runs by path (`app/server.py`, `app/cli.py`, `app/devbox-status`, ...) stay at `app/` as launchers.

Every module lives in a subpackage here, and each subpackage's `README.md` says what it holds. See [docs/design/layout.md](../../docs/design/layout.md) for the whole layout.
