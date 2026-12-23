# app/web/pages

One HTML page per dashboard route, with the scripts only that page uses:

| Route | Page | Its scripts |
|---|---|---|
| `/` | `index.html` | `home.js` |
| `/view/<name>` | `view.html` | `view.js`, `panes.js`, `widget-host.js` |
| `/settings` | `settings.html` | `settings.js`, `settings-api.js`, `settings-sections.js`, `settings-environments.js`, `settings-updates.js` |
| `/graph` | `graph.html` | `graph.js` |
| `/dev/components` | `catalog.html` | `catalog.js` |

`server.page()` reads the HTML from here. It fills in `__DEVBOX_CONFIG__`, inlines the import map and tags every `/static/` URL. A new page script imports from `devbox/ui` and uses the shared components. See [Dashboard UI](../../../docs/design/ui.md).

**Tests:** `tests/web/` (for example `settings-environments.test.cjs`, `ui/widget-host.test.mjs`) and `tests/unit/gateway/test_dashboard.py`.
