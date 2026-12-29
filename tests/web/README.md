# tests/web

The dashboard's JS tests, run with `node --test 'tests/web/**/*.test.{cjs,mjs}'`. They need no DOM and no npm dependencies, except `scripts/`, which skips without Prettier (`npm ci`).

The folders match `app/web/`, apart from the last two:

- `pages/`: the page scripts in `app/web/pages/`. `pages/_dom.mjs` is a small fake DOM for a test that mounts a whole page and runs its effects.
- `ui/`: the component framework, in the same subfolders as `app/web/ui/` (`base/`, `containers/`, `theme/`, `widgets/`, `session/`, `terminal/`, `app/`). A widget's tests sit flat in `ui/widgets/`.
  - `ui/_load.mjs` lets node load the dashboard's ES modules: it resolves the import map. Import it first, then import components and models with its `ui()` helper.
  - `ui/catalog.test.mjs` renders every catalog fixture and compares it with `ui/__snapshots__/`. `UPDATE_SNAPSHOTS=1 node --test tests/web/ui/catalog.test.mjs` accepts a change.
- `desktop/`: the desktop app's page in `desktop/app/ui/`, which draws with the same components.
- `scripts/`: `scripts/format_web.mjs`, the formatter.

The gateway's route tests (static paths, `MOVED_STATIC`, the pages' tagged URLs) are in `tests/unit/gateway/test_dashboard.py`.
