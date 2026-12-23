# app/web

The dashboard, served by the gateway (`devbox.gateway.server`) under `/static/`. URLs carry the release tag (`/static/v-<tag>/...`), and the import map in `ui/importmap.json` is inlined into every page.

- `pages/`: the HTML pages and their own scripts.
- `legacy/`: pre-framework classic scripts that several pages share. Each one goes away once a `ui/` replacement lands.
- `ui/`: the component framework, imported as `devbox/ui`, in `base/`, `containers/`, `theme/`, `widgets/` and `session/` (see [its README](ui/README.md) and [Dashboard UI](../../docs/design/ui.md)).
- `pm-workspace/`: the PM workspace's ES modules, loaded by the session view when PM view turns on.
- `widgets/`: sidebar widgets. The session view imports every file here, in name order.
- `vendor/`: vendored libraries (Preact, htm, dagre, fonts, lucide, the Driftty mobile client).
- `workspace.js`: a shim for pages opened before `pm-workspace/` existed. It must stay at this path.

**Moving a file:** a page opened before an upgrade keeps loading scripts by their old paths, so add the old path to `MOVED_STATIC` in `app/devbox/gateway/server.py`. See [Layout: web](../../docs/design/layout.md#web-pages-and-legacy).

**Tests:** `tests/web/` (`node --test 'tests/web/**/*.test.{cjs,mjs}'`), and the gateway's route tests in `tests/unit/gateway/`.
