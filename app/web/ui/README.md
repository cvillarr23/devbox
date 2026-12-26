# app/web/ui

The component framework, imported as `devbox/ui`. `index.js` exports every component, and `importmap.json` maps the bare specifiers (`devbox/ui`, `preact`, `htm`, `dagre`) for every page. Both stay at this level, so `import … from 'devbox/ui'` is the same whatever moves below.

- `base/`: primitives with no layout of their own: `html`, `icons`, `button`, `badge`, `chip`, `links`, `progress`, `stat`, `bars`, `states`, `cmd`, `markdown`, `fields`, `combobox`, plus `safe-url`, `use-poll` and `markdown-model` (the parser `markdown` renders).
- `containers/`: components that lay out or hold others: `card`, `section`, `list`, `rail`, `tabbar`, `topbar`, `splitter`, `overlay`, `menu`, `thread`, `prompt-card`.
- `theme/`: `tokens.css` (Graphite), `themes/` (one CSS file per other theme and `themes.json`, the manifest), `base.css` (the `dx-*` rules), `boot.js` (applies the theme before first paint), `theme-model.js` and `terminal-theme.js`.
- `widgets/`: the widget registry (`registry.js`), `legacy-widget.js`, and one folder per widget with its view, pure model and panel: `activity/`, `board/`, `files/`, `git/`, `needs/`, `notes/`, `ports/`, `todo/`.
- `session/`: the session menu and new-session modal, the session graph and its model, the work-item, widget-layout and pane-layout models, the PM workspace's model (`workspace-model`), the session list's models (`cards-model`: sort, group, summarise; `home-model`: an `/api/sessions` entry as session-card props) `usage-model` (context size and cache warmth), `stats-model` (the /stats page's tiles, bars and day columns), and `membership` (adopt, detach, the `AdoptPicker` and a PM's `MembershipRequests`).
- `terminal/`: the session page's terminal side: the typing lease (`typing-lease`, with its timing in `typing-lease-model`), the Display choice (`client-mode`), telling the gateway which terminals the page shows and keeping hidden ones until another viewer shows the session (`terminal-viewer`), letting them go while the page is hidden when the gateway can't tell (`hidden-release`), and the shared-browser panel (`browser-panel`, with its `LinksSection`) and its clipboard bridge (`browser-clipboard`).
- `app/`: page chrome that several pages share: "Report a problem" (`report-dialog` with `ReportDialog` and `openReport()`; its pure part in `report-model`) and the update banner (`update-banner` with `UpdateBanner`; its pure part in `update-model`).
- `fixtures/`: the catalog's named states (`/dev/components`), which the snapshot tests and the CI screenshots also read.

A component imports its neighbours by relative path, never through `devbox/ui`, so `index.js` can import it without a cycle.

**Moving a file:** a page opened before an upgrade loads some of these by their old path, so add the old path to `MOVED_STATIC` in `app/devbox/gateway/server.py`.

**Tests:** `tests/web/ui/`, in the same subfolders as here (`base/`, `containers/`, `theme/`, `widgets/`, `session/`), with `_load.mjs` (resolves the import map for node), `catalog.test.mjs` and `__snapshots__/` at the top. See [Dashboard UI](../../../docs/design/ui.md).
