# tests/web

The dashboard's JS tests, run with `node --test 'tests/web/**/*.test.{cjs,mjs}'`. They need no npm dependencies and no DOM.

The folders match `app/web/`:

- `legacy/`: the classic scripts in `app/web/legacy/` (`*.test.cjs`, loaded with `require`).
- `pages/`: the page scripts in `app/web/pages/`.
- `ui/`: the component framework, in the same subfolders as `app/web/ui/` (`base/`, `containers/`, `theme/`, `widgets/`, `session/`). A widget's tests sit flat in `ui/widgets/`.
  - `ui/_load.mjs` lets node load the dashboard's ES modules: it resolves the import map and loads `workspace-model.js` onto `globalThis`. Import it first, then import components with its `ui()` helper.
  - `ui/catalog.test.mjs` renders every catalog fixture and compares it with `ui/__snapshots__/`. `UPDATE_SNAPSHOTS=1 node --test tests/web/ui/catalog.test.mjs` accepts a change.

The gateway's route tests (static paths, `MOVED_STATIC`, the pages' tagged URLs) are in `tests/unit/gateway/test_dashboard.py`.
