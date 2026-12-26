# app/web/pages

One HTML page per dashboard route, with the scripts only that page uses:

| Route | Page | Its scripts |
|---|---|---|
| `/` | `index.html` | `home.js` |
| `/view/<name>` | `view.html` | `view.js`, `panes.js`, `widget-host.js` |
| `/settings` | `settings/settings.html` | `settings/settings.js`, `settings-api.js`, `settings-categories.js`, `settings-fields.js`, `settings-panes.js`, `settings-widgets.js`, `settings-session-layouts.js`, `settings-session-layouts-card.js`, `settings-sections.js`, `settings-environments.js`, `settings-providers.js`, `settings-providers-model.js`, `settings-updates.js` |
| `/graph` | `graph/graph.html` | `graph/graph.js` |
| `/history` | `history/history.html` | `history/history.js` |
| `/stats` | `stats/stats.html` | `stats/stats.js` |
| `/dev/components` | `catalog/catalog.html` | `catalog/catalog.js` |

Settings, graph, history, stats and catalog each have a folder. The home page and the session page stay at the top. Tabs opened before an upgrade load the session page's `panes.js` and `widget-host.js` lazily, so those URLs must not change.

`server.page()` reads the HTML from here, by its path under `pages/`. It fills in `__DEVBOX_CONFIG__`, inlines the import map and tags every `/static/` URL. A new page script imports from `devbox/ui` and uses the shared components. See [Dashboard UI](../../../docs/design/ui.md).

**Tests:** `tests/web/pages/` (`settings-categories.test.cjs`, `settings-environments.test.cjs`, `settings-providers.test.mjs`, `settings-session-layouts.test.cjs`, `settings-widgets.test.cjs`, `widget-host.test.mjs`) and `tests/unit/gateway/test_dashboard.py`.
