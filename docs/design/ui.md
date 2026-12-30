# Dashboard UI: design system

The dashboard's pages and widgets are built from one shared component set on one set of design tokens. The design and its decisions come from the #398 design spike ([design artifact](https://claude.ai/artifact/Aof4ZC8pzNt7y46iShD89n)). This page is the working reference: the principles, the tokens, the framework, and how to add a component.

Browse every component in each of its states at **`/dev/components`** on any gateway (behind the usual login).

## Principles

When two designs both look fine, the one that follows these wins.

1. **What needs me comes first.** Anything waiting on the user is the most visible thing on every screen: prompts, Needs-me items, failing PRs and blockers. Amber (`--waiting`) means "you", and nothing else borrows it. Counts show on folded headers, cards and rail rows.
2. **The terminal is the hero.** Surfaces are quiet graphite with one accent, and colour carries state, never decoration. No gradients, illustrations or coloured panels. A tinted badge is the loudest element at rest.
3. **One component, every screen.** Pages and widgets compose the shared components and don't write their own DOM or CSS. A page may set layout (grid, columns), never colours, sizes or borders. The phone gets the same components at the comfortable size, not a separate look.

Engineering rules that ride along:

- **Agent and user text is untrusted.** Render it as plain text, or as Markdown through `<Markdown>`, which maps `parseMarkdown`'s token tree to vnodes and keeps only http(s) links (`safeUrl`). `dangerouslySetInnerHTML` is not allowed anywhere, plugins included.
- **Focus is visible.** Every interactive element shows the `--focus` ring under `:focus-visible`.
- **Contrast is checked.** Every token pair the components use passes WCAG AA in each theme and mode, and AAA for body text in high contrast. `tests/web/ui/theme/tokens.test.mjs` enforces this.
- **Motion is functional.** 120–180ms, for changes the eye should follow. There is none under `prefers-reduced-motion`.

## Tokens

`app/web/ui/theme/tokens.css` holds every colour, type, space, radius, size and motion value as CSS custom properties. A theme is a set of overrides for those tokens and nothing else.

| Group | Tokens |
|---|---|
| Surfaces | `--bg`, `--surface`, `--surface-2`, `--line`, `--line-soft` |
| Text | `--fg`, `--muted` |
| Accent | `--accent`, `--accent-fg`, `--accent-soft`, `--focus` (blue also means "agent working") |
| State | `--waiting` (needs you), `--soon` (check soon), `--done`, `--bad` and `--merged` (merged PRs only), each with a `-soft` partner for tinted badges; `--bad-fg` is text on `--bad` |
| Terminal | `--term-bg`, `--term-fg` |
| Type | `--font-sans` (IBM Plex Sans), `--font-mono` (JetBrains Mono), `--fs-lg`, `--fs`, `--fs-sm`, `--fs-xs`, `--lh` |
| Space | `--s-1` … `--s-7` (2, 4, 8, 12, 16, 24 and 32px) |
| Size | `--hit`, `--ctl-h`, `--ctl-sm`, `--check`, `--icon`, `--pad-x`, `--gap`, `--row-y`, `--r-panel`, `--r-ctl` |
| Elevation and motion | `--shadow-1` (raised cards), `--shadow-2` (modals, sheets), `--dur-1`, `--dur-2`, `--ease` |

Mono is for things a person might copy or scan in a column: times, refs, branches, commands and kinds.

**Themes and modes.** Each theme declares the modes it supports in `app/web/ui/theme/themes/themes.json` (see Themes below): Graphite (the default, graphite and blue) and Grove (cream and green, Figtree, a tokens-only proof of concept) have light and dark; High contrast has dark only. A choice is a theme plus a mode: `light`, `dark` or `system`, which follows `prefers-color-scheme` and is offered only for a theme with both modes. A one-mode theme always shows its mode and keeps the stored one, so leaving it brings back what the user had. Graphite following the system switches to High contrast under `prefers-contrast: more` (its `contrastFallback` in the manifest). `app/web/ui/theme/boot.js` applies the result as `data-theme` and `data-mode` on the root, from this browser's choice (`setAppearance`, stored as `devbox.theme` and `devbox.mode`) or else the gateway default (`appearance.theme`, `appearance.mode`); Settings › Appearance offers Theme, Mode and Follow system. A single stored theme from before modes migrates: `system`, `light` and `dark` become Graphite following the system, light or dark, and `hc` and `grove` keep their theme. A theme is `:root[data-theme="x"]` for its first mode plus `:root[data-theme="x"][data-mode="dark"]` for the dark mode of a two-mode theme; the contrast test checks every declared theme and mode. `app/web/ui/theme/terminal-theme.js` recolours the terminals (ttyd and Driftty iframes) from `--term-bg`, `--term-fg` and its own ANSI sets whenever `data-theme` or `data-mode` changes; the terminal stays dark in light mode.
**Sizes (density).** There is one design language at two sizes, and only the metrics change. `data-density="compact"` (15px text, 32px controls, 36px rows) applies with a fine pointer wider than 700px. `comfortable` (16px, 44px, 48px) applies on touch and phones. `boot.js` sets it, with a stored override (`setDensity`). Any element can set `data-density` to size its subtree, as the catalog does.

## Themes

A theme is one CSS file and one manifest entry. Nothing else in the code lists themes: `theme-model.js`, the `appearance.theme` setting's choices, Settings › Appearance, the catalog and `scripts/render_catalog.py` all read the manifest.

**Add a built-in theme:** put `app/web/ui/theme/themes/<id>.css` and add an entry to `themes/themes.json`. Graphite, the default, stays in `tokens.css`.

| Manifest field | Meaning |
|---|---|
| `id` | Lowercase letters, digits and dashes. It is the `data-theme` value and what is stored, so it never changes once shipped. |
| `label` | The name in the Theme select. |
| `modes` | `["light", "dark"]`, `["light"]` or `["dark"]`. A theme with both can follow the system. |
| `file` | The CSS file next to the manifest. Built-in only, and absent for Graphite. |
| `font` | Optional: the family the theme brings, for the hint. |
| `contrastFallback` | Optional: the theme to use instead when the user follows the system and the OS asks for more contrast. Graphite sets `hc`. |

**Loading.** The gateway serves every theme file, built-in then custom, as one stylesheet at `/themes.css` (an ETag, revalidated each time), linked in each page's `<head>` after `tokens.css`. It blocks rendering, so a theme never flashes. It lists the themes for the page in `window.devboxThemes` (`/page-config.js`), which `theme-model.js` reads. `boot.js` sets `data-theme` and `data-mode`, and the file's rules match them.

**What a theme file may contain.** For each mode it declares, one rule: `:root[data-theme="<id>"]` for its first mode and `:root[data-theme="<id>"][data-mode="dark"]` for the dark mode of a two-mode theme. Inside, only custom properties that `tokens.css` declares, and `color-scheme`. Those are the colours (`--bg`, `--surface`, `--surface-2`, `--line`, `--line-soft`, `--fg`, `--muted`, `--accent`, `--accent-fg`, `--accent-soft`, `--focus`, `--scrim`, `--shadow-1`, `--shadow-2`), the state colours (`--waiting`, `--soon`, `--done`, `--bad`, `--merged` with `-soft`, and `--bad-fg`), the terminal (`--term-bg`, `--term-fg`), the faces (`--font-sans`, `--font-mono`) and the sizes and motion (`--fs*`, `--lh`, `--s-*`, `--r-*`, `--dur-*`, `--ease`). A theme sets the colours and, if it wants, a face; leave density and sizes alone. A theme may also declare `@font-face` for the face it names. The contrast test (`tests/web/ui/tokens.test.mjs`) covers every built-in theme and mode.

**User themes.** Drop a theme into `$DEVBOX_STATE_DIR/themes/` (`/data/themes/` in the container): a `themes.json` with the same `id`, `label`, `modes` and optional `font` and `file` (default `<id>.css`), plus the CSS file. Nothing to turn on: reload and it is in Appearance with a "custom" tag and in `/dev/components`. `docs/examples/user-theme/` has a sample. The gateway checks each theme and skips one that fails, with a log line naming why. The rules:

- The id is not a built-in's and not `system`, `light` or `dark`; the file is a `.css` file in that folder, at most 256 KB.
- The CSS has only the theme's own `:root[data-theme="<id>"]` rules (and its `[data-mode="light"|"dark"]` forms) and `@font-face` blocks. Every property is a known token or `color-scheme`. No `@import`, no nesting, no other selectors.
- No `url()` in a value. The CSP stays `style-src 'self'; font-src 'self'`, so nothing remote loads.
- A font comes from the folder: put it in `themes/fonts/` (`.woff2`, `.woff`, `.ttf` or `.otf`, at most 2 MB) and write `src: url("fonts/<file>")` in an `@font-face`. The gateway serves it under `/static/user-themes/fonts/`. Remote fonts and `data:` URIs are refused.

A theme is picked per browser (Appearance) or as the gateway default (`appearance.theme`, which accepts a custom id while its folder has it). If a stored theme is no longer there, the browser falls back to the gateway default, then Graphite.

**Plugins.** A plugin folder can carry themes in the same layout: one CSS file and one manifest entry. #343's plugin system can load it without a second format.

## Framework

Preact 10 + htm, vendored with no build step (the #398 ADR):

- `app/web/vendor/preact/` holds `preact.module.js`, `hooks.module.js`, `htm.module.js` and `render-to-string.module.js`. Versions are in `REVISION` and licenses in `LICENSE`. The fonts are in `app/web/vendor/fonts/`. `app/web/vendor/dagre/` holds dagre's ES module build (with graphlib bundled), which lays out the graph view.
- `app/web/ui/importmap.json` maps `preact`, `preact/hooks`, `htm`, `dagre` and `devbox/ui`. A page puts `<!--devbox-importmap-->` in its `<head>`, and `page()` in `app/devbox/gateway/server.py` replaces it with the import map. That happens before the `/static/` URLs get the release tag, so module URLs are versioned like every other asset.
- Templates are tagged literals, not JSX: ``html`<${Row} title=${t}/>` ``. htm escapes text by default.
- Everything is an ES module: pages, components and models import each other, with no `window` globals between them. `pages/settings/settings-updates.js` and `settings-environments.js` are the last classic page scripts.

**When to add Vite** (React or Preact): when TypeScript is wanted, when the desktop app needs a bundled build anyway, or when a library worth having can't run without a bundler. Moving over is mechanical: htm templates become JSX.

A page using the components:

```html
<link rel="stylesheet" href="/static/ui/theme/tokens.css">
<link rel="stylesheet" href="/themes.css">  <!-- every theme file, built-in and custom -->
<link rel="stylesheet" href="/static/ui/theme/base.css">
<!--devbox-importmap-->
<script type="module" src="/static/ui/theme/boot.js"></script>
<script type="module" src="/static/pages/my-page.js"></script>
```

```js
import {html, render, Section, List, Row, Badge, Empty, usePoll} from 'devbox/ui';
```

## Components

All of these are exported from `devbox/ui` (`app/web/ui/index.js`) and styled by `dx-*` classes in `app/web/ui/theme/parts/`, by area ([which file](../../app/web/ui/README.md#where-a-css-rule-goes)). Pages link `ui/theme/base.css`, which imports the parts in cascade order; the gateway serves them joined, as one file:

| Family | Components |
|---|---|
| Actions | `Button` (primary, ghost, danger; sm; icon, loading), `IconButton`, `Menu` (overflow ⋯, destructive item last, a `suggested` item tinted; an action sheet on a phone), `SessionActions` (the session ⋯: for a session with an attention block, Snooze 1 hour / until tomorrow 9:00 / until next event, Dismiss, Mark unseen, Nudge or Tell PM, and Workflow and settings… (the `SessionSettings` panel), each only when it applies; then Open, Terminal, Hand off, Restart, Copy name, Kill; Hand off to a new session is suggested past the high context level with its live Kill dialog; classic scripts use `session-actions.js`'s `mount`) |
| Status | `Badge` (tones), `Dot`, `StatusBadge`, `ContextBadge` (context past the warn or high level), `Kind`, `Time`, `Progress` |
| Numbers | `StatGroup` and `Stat` (headline tiles), `BarList` (captioned horizontal bars), `DayBars` (a column per day, with a table for screen readers) |
| Attention | `AttentionReason` (the reason on a card's name line: icon in the level's colour, the PR ref as a link, the age), `StepTrack` (one segment per workflow step, in place of the todo bar), `LifecycleStrip` (the labelled steps with counts, and a line per PR), `LevelHeader` (a level group's header, foldable), `RollupBadge` (a PM's "3 need you · 1 unreaped"); the pure model is `ui/session/attention-model.js`, over the node's `attention` block ([Attention](attention.md)) |
| Work | `PR` (one line per PR), `PRBadge`, `WorkItem` (GitHub issue or Jira key) |
| Lists | `List`, `ListGroup` (a labelled run of rows, such as one day), `Row` (lead column, title, meta line, trail; optional `detail` under the meta line), `Check`, `Chip`, `FilterBar` (single-select, or `multi` for independent chips) |
| Containers | `Section` (the widget shell, foldable), `Stack`, `Card`, `SessionCard`, `TopBar` (with `PageActions`: New session, Settings, Report), `TabBar` (the phone's bottom tabs), `Splitter` (resizes the pane beside it: drag, arrow keys, Home and End, double-click resets), `SettingsShell` and `CategoryNav` (a category list beside one scrolling pane; on a phone, list then detail with the hidden pane `inert`), `ServiceList` and `ServiceRow` (a list of connected services: icon, name, status badge, summary, an expandable body), `SortableList` (rows reordered by dragging a handle with mouse or touch, or with the arrow keys, Home and End on it; each move is announced) |
| States | `Empty` (one line or big), `Loading` (skeleton), `ErrorRetry` (countdown retry) |
| Forms | `Field`, `Input`, `Textarea`, `Select`, `Combobox`, `Switch`, `Seg` |
| Overlays | `Modal`, `Sheet`, `Overlay` (scrim, Escape to close), `openOverlay(view)` (a dialog opened from outside a component tree), `confirmModal(text)` (a question in place of `confirm()`) |
| Text | `Markdown`, `Cmd` (copyable command), `Icon` (Lucide paths), `Tip` (an instant tooltip on hover, focus or tap, in place of the native `title`) |
| Domain | `ActivityFeed` (journal and event-log rows by day; its pure model is `ui/widgets/activity/activity-model.js`), `GitStatus` (a checkout's branch, uncommitted work and worktrees; `ui/widgets/git/git-model.js`), `FileUploads` (a drop zone and a row per upload, from `DropZone` and `FilePick`; `ui/widgets/files/files-model.js`), `WorkBoard`, `Effort` and `Decisions` (the work-manager board; `ui/widgets/board/board-model.js`), `PortsList` (the ports a session listens on, with preview links; `ui/widgets/ports/ports.js`) |
| PM workspace | `PromptCard` (a pending prompt: permission, plan with its read-to-the-end gate, question steps; locked while someone types, `readOnly` with the reason where the page can't answer; `ui/session/prompt-answers.js` asks its confirmations and sends the answer), `Thread` and `Compose` (a message thread and its compose box) |
| PM rail | `RailRow` (lead dot or icon, title and time, meta line, todo bar, an optional `detail` under it, fold and ⋯; `ring` outlines one that needs you; `dots` draws it as its lead with the count over it), `LevelDot` (an attention level as the lead), `RailGroup` (a section head, or a folded one; a hairline with `dots`), `RailActions`, `RailFold` (Fold rail / Expand rail), `StateDot` |
| Graph | `GraphCanvas` (pan, zoom, Fit, legend), `GraphNode`, `GraphEdge`, `GraphLegend`, `GraphFilters` (a `multi` FilterBar of node types and Needs me only), `GraphDetail` (the selection panel), `GraphTree` (the phone's rows); the pure model and layout are `ui/session/graph-model.js` |
| Page chrome | `ReportDialog` and `openReport()` (Report a problem; `ui/app/report-model.js`), `UpdateBanner` (`ui/app/update-model.js`), the attention feed (`ui/app/attention-feed.js`: `mountChrome()` puts the needs-you count in a page's title and favicon, and `onAttention(listen)` gives the count and each `attention` event. One shared worker, `attention-worker.js`, holds `/api/events` for every tab. Where shared workers are missing the page holds the stream, and polling `/api/sessions` covers a refused stream. Pure part: `attention-feed-model.js`). The devbox mark is `ui/app/mascot.js`, a 16x16 developer in a box: a session page's favicon poses it by agent state (working bobs, waiting looks up, done smiles, anything else sleeps) with the hoodie in the session's colour. In the top left of every page it is the one link home; no page adds a "Sessions" link of its own |
| Session page | `LinksSection` (links agents sent, above the widgets; `ui/terminal/browser-panel.js`), `AdoptPicker` and `MembershipRequests` (`ui/session/membership.js`) |
| Behaviour | `usePoll(fn, ms, {enabled})`, which stops while folded or hidden, and `LegacyWidget` |

Choosing a picker: use a segmented control (`Seg`) for up to four fixed options, a `Select` for a longer fixed list, and a `Combobox` for an open-ended or searchable list. A `Combobox` option may be `{value, label, detail}`, where the detail (such as a model's context and price) shows right-aligned and the optional label shows in place of the value that is filled in, and `foot` adds a line under the list.

## Adding a component

1. **Check the catalog first.** If an existing component plus layout does the job, use it.
2. **Write the module** in the `app/web/ui/` subfolder it belongs to (`base/`, `containers/`, `widgets/<widget>/` or `session/`; see [its README](../../app/web/ui/README.md)): a function component using `html` and `cx`, with props named like its neighbours'. Put its styles in the [file for its area](../../app/web/ui/README.md#where-a-css-rule-goes) under `theme/parts/` as `dx-<name>` rules that use only tokens.
3. **Add fixtures** in `app/web/ui/fixtures/`: one named state per case that matters (default, empty, loading, error, long text, narrow, hostile text). Use generic examples such as `acme/web` and `JIRA-214`. Register the group in `fixtures/index.js`. The catalog, the snapshot tests and the CI screenshots all read this one list.
4. **Export it** from `app/web/ui/index.js`.
5. **Snapshot it:** `UPDATE_SNAPSHOTS=1 node --test tests/web/ui/` writes `tests/web/ui/__snapshots__/<group>.html`. Review the diff and commit it.
6. **Look at it** at `/dev/components` in each theme, at both sizes, and at phone and desktop widths. A PR touching `app/web/` gets the same views as the `ui-catalog-screenshots` artifact (linked from the *UI screenshots* job summary), rendered by `scripts/render_catalog.py`: one shot per fixture state, theme and screen, named `catalog-<group>--<state>--<theme>--<screen>.png`. It is not a merge gate.

Tests run with `node --test 'tests/web/**/*.test.{cjs,mjs}'`, with no DOM and no npm dependencies (the formatter's own tests skip without Prettier). `tests/web/ui/_load.mjs` resolves the import map for node. Import it first, then import the components dynamically.

## Code style

Prettier formats the JavaScript and CSS in `app/web/`, `tests/web/`, `desktop/app/ui/` and `desktop/scripts/`, except vendor files and snapshots. It is a development tool: nothing from npm is shipped, and the dashboard still has no build step.

```sh
npm ci                                # once: installs the pinned Prettier
node scripts/format_web.mjs --write   # or --check; add file names to do only those
```

**Use the script, not Prettier itself or an editor's format-on-save.** htm drops whitespace that contains a line break, but Prettier treats a line break as a space. Breaking a line at `text <b>` would lose the space without a warning. The script compares what each template renders before and after, leaves a file alone when that would change, and names the lines to fix.

The commit that first formatted these files is listed in `.git-blame-ignore-revs`, so that blame shows who last changed the code itself. GitHub reads the file on its own. For `git blame`, run this once per clone: `git config blame.ignoreRevsFile .git-blame-ignore-revs`.

What a formatter can't fix:

- **Spaces that show.** Write a space beside a tag or `${…}` as `${' '}` when the line may break there: ``html`Keeps${' '}<code>${name}</code>` ``. Between two `${…}` that need no space, write nothing: `${a}${b}`.
- **No nested ternaries.** Use `if` with early returns in a small function, or a lookup object. One ternary is fine.
- **One statement per line.** That includes the body of an `if`, a `try` and an arrow function with braces.
- **Name a template that goes in an attribute.** Write ``const footer = html`…`;`` first, then `footer=${footer}`. A single short tag, such as an icon, can stay in place.
- **Split a large component.** Give each part that has its own condition or handlers a small component or function whose name says what it shows. A reader should see the whole of a component's template at once.

## Overridable components (registry)

Plugins may replace exactly six components. Core always renders them through `registry.get(name)`:

| Name | Contract | Props |
|---|---|---|
| `session-card` | 1 | `{session, actions?}`; session is `{name, title?, state, wi?, todo?: [done, total], blocked?: true or a count, needs?, age?, prs?}`; the optional `attention` (the node's attention block) and `pm` (its live PM) draw the quiet attention card, `provider: {label, model, usage?}` marks a session on a model provider, and `model: {id, short, via}` names the model the session runs on and what serves it; an override that ignores them still fits |
| `widget-shell` | 1 | `{title, badge?, defaultOpen?, open?, onToggle?(open), heading?: 2–6, children}` |
| `status-badge` | 1 | `{state: waiting\|working\|idle\|done\|ended, ciWait?: {ref, since}, now?}`; `ciWait` (a pending `devbox wait-ci`) shows "Waiting on CI" in place of idle or working, and an override that ignores it still fits |
| `attention-reason` | 1 | `{att, todo?: [done, total], prs?: [{repo, n, url}], now?}`; `att` is the node's `attention` block |
| `step-track` | 1 | `{att, todo?: [done, total]}`; one segment per `att.steps` entry, the step in work filled by its count or the todo |
| `pr-badge` | 1 | `{pr: {repo, n, state: open\|draft\|merged\|closed, checks?, title?, url?, review?: in_review\|changes_requested\|approved\|merge_ready, failed?: [check names]}}`; `review` and `failed` are optional additions, so an override that ignores them still fits |

```js
window.devbox.ui.override('session-card', {contract: 1, component: CompactSessionCard, source: 'my-plugin'});
```

An override declares the contract it implements. It is refused if its major doesn't match the core's. If it throws while rendering, an error boundary renders the default instead. Both cases are recorded in `registry.errors()` for Settings › Plugins, and the catalog shows installed overrides beside their defaults. A contract's major changes only when its props change incompatibly.

## Home page

`app/web/pages/home.js` renders the sessions page from `/api/sessions`. `app/web/ui/session/home-model.js` turns an entry into the `session-card` props (`cardSession`: title, work item, todo, needs below it, PRs from `pr_list`) plus `attention`, the live `pm`, `model` and, for a session on a model provider, `provider` with its usage against the model's window (and the cost on a provider that bills per token). Every card of a session with a known model shows it as one `Badge` in the footer: a chip icon and a short name (`shortModel`: "Opus 5.5" for a Claude id, else the id's last path segment), with "<full id> on <provider or plan>" as the tooltip and accessible name. A provider, Codex or Pi session's usage sits beside it. The node's `model` is `{id, via}`: the model of the latest usage, else the launch model. By default the page groups sessions by attention level with `attention-model.js`'s `group`: Needs you, Check soon, On track and Idle, the oldest attention first, under a foldable `LevelHeader` (Idle starts folded, and the folds are kept per browser). An attention card is quiet. The reason sits on the name line, the step track replaces the todo bar, a badge shows only for CI red, stuck or stalled, a seen session is dimmed in place, and the footer holds the parent PM, the one action that fits the reason (Answer, Review PR, Open checks, Nudge, Tell PM, Open) and the ⋯ menu with the attention actions. A click on a link, button, menu or track segment doesn't open the card. The page renders cards through `registry.get('session-card')`, so an override applies there. What the contract has no slot for (unread, parent ended, children, disconnected) rides in `actions`. A phone gets `Section`s of `Row`s with the same data. The page sets only layout (the card grid) in its own CSS.

## Settings page

`app/web/pages/settings/settings.js` renders `/settings` in a `SettingsShell`. `settings-categories.js` (pure, tested by `tests/web/pages/settings-categories.test.cjs`) holds the categories and the cards each one shows. It places every registry section from `GET /api/settings` on a card: by key first (`KEY_CARD`, `PREFIX_CARD`, for a section split across cards), else by section (`SECTION_CARD`). A section it doesn't know becomes its own card in General, so a new registry section shows up without a page change; give it a card in `CARDS` to put it elsewhere. A setting's title is the registry's `label`.

A service joins Agents or Integrations as one `CARDS` entry with `kind: 'service'`: a plain one shows its registry settings and "Configured" or "Not set", and one with its own body (GitHub, Environments, Model providers) gets a branch in `settings-panes.js`'s `serviceView`.

The hash is the route: `#category` or `#category/card`, such as `#integrations/github`. An unknown hash goes to General. The filter matches title, key and description in every category and shows the matches under category headings. Widgets edits `widgets.layout` with `ui/session/layout-model.js`, the same model a session's layout menu uses.

## Graph page

`/graph` draws the session tree as a layered graph, read left to right: sessions (work manager, PMs, workers), then each session's work item (a GitHub issue or a Jira key), then its PRs inside one box per repo. Each root session (usually a PM) gets a lane, a band named for it, laid out on its own and stacked top to bottom by name, so several PM trees never overlap; a repo box is per lane, and a work item or PR that two lanes share is drawn in the first with an arc from the other. A work item that several sessions share is one node, and a Jira key whose PRs span repos fans out into each repo's box. Links between work items (blocks, relates to) are dashed arcs, drawn only when both ends are on the graph. They come from the work item's `links`: for a GitHub issue, the first 10 issues it blocks and is blocked by, read from its PR's closing issue in the PR watcher's existing query; for a Jira key, its issue links, from the same lookup that fills its title. Neither costs a request of its own. `?root=<session>` shows that session and everything below it. Who messaged whom is a layer of its own, off by default (below).

The graph answers three questions: who needs you, who is blocked on what, and how each epic stands.

- **Halos.** A session's border and ring follow its attention level ([attention.md](attention.md)): `--waiting` for needs you, `--soon` for check soon, none for on track, and dimmed for idle. Its meta line gives the reason and its age ("PR ready for review · 12m") when the level asks for you. The bar along its bottom is its todo, or the share of its workflow steps done when it has no todo. A PM node and its lane's name carry the PM's roll-up ("2 need you · 1 unreaped").
- **Epics** (on by default). A work item whose parent is an epic (a GitHub sub-issue's parent or a Jira parent) links to one epic node with a dotted line. A PM whose own work item is the epic links to that same node. The epic shows how many of its sessions need you and how many of their PRs merged.
- **Blocked-by** (on by default). Blocking links between work items, and the board's dependencies between efforts (read from each work manager's `board` widget and bound to session uids), are red dashed arcs. Other links between issues stay muted and dashed.
- **Subagents** (off by default). Each agent's active subagents, from its hook signals, hang off its session.
- **History** (off by default; 7d, 30d or all). The History chip adds ended sessions from `GET /api/history`, with their merged PRs and closed issues, greyed and dashed under their epic and lane. An ended session hangs under its parent by uid, never under a live session that reuses the name. An earlier PM sits at the head of the lane of the PM that took over from it, with a dashed *preceded by* edge. The successor is the ended PM that names it as predecessor, else the live session whose own work item is the same epic. A chain with no live PM keeps a lane of its own, after the live ones. History goes last in the 200-node cap. `?history=<range>` keeps the chip on across reloads, and `?epic=<key>` shows only the sessions on that epic, with their paths to their roots. The List/Graph switch in the top bar moves between it and the home page.

- **Data.** `app/web/pages/graph/graph.js` follows the gateway's event stream (`GET /api/events`) and lays each node's live fields over its `/api/sessions` entry (`ui/session/graph-live.js`). It reads `/api/sessions` again only when a session starts or ends, for what only that list has (ports, metadata). While the stream is down, it polls `/api/sessions` every 5 seconds instead. A refused stream (too many open) is opened again after 15 seconds. Each entry is mapped with `cardSession` plus its parent link, full work-item key, attention, roll-up, epic and subagents. `ui/session/graph-model.js` builds the nodes and edges (`build`) and runs dagre (`layout`). The layout runs again only when the graph's structure changes (`structureKey`). An event that only changes state, such as a session starting to wait or a check going green, redraws every node where it was (`place`).
- **Messages** (off by default). The Messages chip draws one arc between each pair of sessions whose agents have messaged each other, with the total count, an arrow at each end that was sent to, and the count per direction in its tooltip. Like board deps, the arcs don't affect lanes or where nodes sit. The counts come from `GET /api/messages/edges`, which the gateway counts as it routes each `devbox-msg` send, bound to session uids; messages sent before that index existed, the dashboard's own messages and the gateway's notices are not counted. The page reads it only while the chip is on, then every 10 seconds. The phone's rows don't list messages; its canvas draws them.
- **Filters.** The layer chips (Sessions, Work items, PRs, Repos, Epics, Blocked-by, Subagents, Messages) drop a layer from the graph and lay it out again. With work items hidden, sessions link straight to their PRs. *Needs me only* dims everything except sessions at the needs level, sessions with open Needs-me items, and PRs whose checks fail.
- **Size.** The graph shows at most 200 nodes, sessions first, and says how many it left out. A lane with more than 60 nodes starts folded to its PM, which shows how many sessions it folds; the lane's Fold/Unfold button flips it.
- **Selection.** A click or Enter on a node selects it and opens it in the panel on the right. A second click or Enter on the selected node opens it: a session's page, or the issue, epic or PR on GitHub or Jira in a new tab. A session shows as its `session-card` through the registry, with Terminal and Open. A work item lists its sessions, links and PRs. An epic shows its roll-up, its PM and its items. A PR shows what it was opened for. Work items, epics and PRs have a GitHub or Jira link.
- **Phone.** At 700px and narrower the page shows an indented tree of rows instead: one section per root with children, the standalone sessions, then the links between issues. Each row's dot follows its level, with the reason as a badge and what blocks it ("⟵ JIRA-1"). The History chip sits beside *Open graph*, and ended rows show only while it is on. *Open graph* switches to the canvas, with the selection under it.
- **Ended sessions.** An ended session has no card actions, and opening it goes to its `/history` entry, since a live session may hold its name now.

## History page

`/history` (`app/web/pages/history/`) lists every session that ended in a range (7d, 30d or all) from `GET /api/history`. Each epic is a `Section`, with a PM `ListGroup` per PM (running or ended) and a `Row` per session. A row shows its work item (and whether it closed), its PR pills, how long it ran and when it ended. The search box matches a session name, issue or PR, and searches after typing pauses. A ticket drops any answer that a later range or search superseded. Each epic links to `/graph?history=<range>&epic=<key>`. `?range=` and `?q=` keep the view in the URL. `ui/session/history-model.js` holds the pure parts: the rows, durations, the graph link, and the ended sessions as graph sessions.

## Stats page

`/stats` (`app/web/pages/stats/`) shows the numbers `devbox stats` prints, from `GET /api/stats?since=7|30|90&install=` (see [Session usage](../guide/usage.md#devbox-stats-usage-cost-and-reliability-over-days)). The toolbar has a `Seg` for the range and a `Select` for the install: this install, all installs, then each install that pushes to this gateway (the `installs` list the answer carries). A `Select` and not a `Seg`, because the list has no fixed length. A `StatGroup` of headline tiles comes first (sessions ended, estimated cost, PRs merged, cost per merged PR, median lifetime). Then come five `widget-shell` sections:

- **Sessions**: ended and PRs merged per day; by agent, environment, and model family and effort; top skills (the rest of the catalog as one `other` row).
- **Estimated cost**: per day and per merged PR by day; by model family with its tokens, by family and role (PM or worker), and by role.
- **Reliability**: each event kind per 100 ended sessions, and events per 100 sessions by devbox version.
- **Latency**: the status tick's p50, p95 and failures, and spawn and terminal-switch p50 and p95 by environment type.
- **Feature use**: dashboard features, CLI commands and MCP tools, top ten each.

The page draws its charts with `DayBars` (a column per day, with a table for screen readers) and `BarList` (captioned horizontal bars). Both are one series in `--accent`, with each value written out as text. The day that isn't closed yet (`closed: false` in the answer's `days`) is a hatched column with "still open" in its title and table, and a note under the summary line says its numbers can grow. The summary line says where the numbers come from, so "nothing leaves this machine" shows only for this install. A ticket drops an answer that a later range or install superseded. An unknown install (404) shows a message with "Back to this install"; a network failure shows the retry. `?range=` and `?install=` keep the view in the URL. `ui/session/stats-model.js` holds the pure parts: formatting like the CLI, the tiles, the bar rows, the install options and the day columns. Every page's `PageActions` links to it with the chart icon.

## PM workspace

`app/web/pm-workspace/` draws the PM's page (see [pm-workspace.md](pm-workspace.md)). The rail is `RailRow`s under `RailGroup` heads: Needs me, Messages, Graph, this session, then Children (the session tree, folded below a row until its twisty opens it), Shells, the rail's actions and merge policy, Browser, and a folded Ended. A child row shows its state dot, title and age, then its name, prompts, unread messages, Needs-me count, PR pills through `registry.get('pr-badge')`, work item, usage and connection, with the agent's todo as a thin bar. Each row's ⋯ is `SessionActions`. A failed rail action shows as an error line at the top of the rail, and confirmations are `Modal`s. The child pane is the child's header (title, ⋯, state, PRs, typing chip, work item, unread), its `PromptCard`s and the links agents sent. On a phone the header is hidden so the terminal gets the room; the child's actions are on its rail row's ⋯. The Needs me view lists every prompt as a `PromptCard`, oldest first, over the Needs-me panel. Messages is a `FilterBar` of threads over a `Thread` and `Compose`, polled every 5 seconds while it is shown. The New child form is `Field`s. The Graph view embeds `/graph?root=<pm>&embed=1`, the graph page without its top bar, scoped to this PM's subtree; opening a live session there selects it in the workspace. Its frame exists only while the view shows, so leaving the view closes the graph's event stream. On a phone the bottom tabs are a `TabBar`.

## Session page layout

The session page (`app/web/pages/view.html`) is three panes in a row: the PM rail (on a PM's page only), the terminal and the widgets. Their layout rules are `.dx-panes` in `theme/parts/panes.css`, and the catalog's *Workspace layout* group shows them at each width. `app/web/ui/session/pane-layout-model.js` holds the rules, and `app/web/pages/panes.js` applies them to the page:

| Window | Layout (`data-layout`) | Rail | Widgets |
|---|---|---|---|
| 1440px and wider | `wide` | resizable (220–480px), folds to dots | resizable (280–720px), folds to a strip |
| 1100–1439px | `dots` | status dots; the expand button opens the full rail over the terminal | as at `wide` |
| 701–1099px | `drawer` | status dots, as above | a drawer over the terminal, opened from the top bar's **Widgets** button and closed by it or Escape |
| 700px and narrower | `phone` | the Children tab | the Widgets tab (see below) |

- **Remembered per browser**, in localStorage: `devbox.railWidth`, `devbox.railFolded`, `devbox.width` (the widgets) and `devbox.collapsed` (the widgets folded). A narrow window makes the stored widths give way, rail first, so the terminal keeps 480px. Widening the window brings them back.
- **The terminal's size.** Only a layout change, a fold, a drag or the window itself changes the terminal's box. The rail's peek and the widgets drawer lie over it. Each change of box reaches zellij through ttyd's fit, and so it resizes the session for every viewer. A splitter drag captures the pointer, and `body.resizing` turns pointer events off on every iframe until it ends.

## Widgets

A sidebar widget is a file in `app/web/widgets/` that calls `devbox.registerWidget(...)`. The session view lists that directory and imports each file as an ES module, in name order, so a new widget needs no other edit and may import from `devbox/ui`. A file that fails to load is logged and skipped. A component widget that throws while rendering shows its own "Widget failed:" line, and the other widgets keep working. The widget host (`app/web/pages/widget-host.js`) renders each one, in `order`, inside the `widget-shell` component, with a header badge and a fold state remembered per browser (`closed.<id>`). A widget that sets `defaultOpen: false` starts folded until the user opens it (Agent todo does).

A widget comes in one of two forms:

- **Component:** `registerWidget({id, title, order, component})`. It renders as `<component ctx open setBadge/>`. Subscribe and poll in effects keyed on `open` (`ctx.watchWidget`, `ctx.poll`), returning the unsubscribe, so a folded widget makes no requests. Unmounting is the teardown. `widgets/08-activity.js` is the reference.
- **Mount:** `registerWidget({id, title, order, mount(el, ctx)})`, for today's widgets. `LegacyWidget` runs `mount` once into the shell's body. A function it returns, or `widget.unmount(el, ctx)`, runs on teardown, and a throw or a rejected promise shows the "Widget failed:" line. These hooks are optional: `refresh(ctx)` runs when the tab is visible again or the session reconnects, and `onCollapse(ctx)` and `onExpand(ctx)` run on fold and unfold.

Each widget gets its own `ctx`, built on the page's shared one (`session`, `meta`, `status`, `api`, `setMeta`, `prefs`, `focusTerminal`). It undoes everything the widget set up when the widget unmounts:

| Member | Does |
|---|---|
| `onMetaChange(cb)`, `onStatusChange(cb)`, `watchWidget(name, cb)` | Subscribe. Each returns an unsubscribe, and all of them are undone on teardown. |
| `poll(fn, ms)` | Runs `fn` now and every `ms` while the widget is unfolded and the tab is visible. It also runs at once on unfolding, becoming visible or coming back online. Runs never overlap. Returns `stop()`. |
| `onDispose(fn)` | Runs `fn` on teardown. Cleanups run newest first. |
| `setBadge(text, {tone})` | Text in the header, such as Needs me's "3 open" (`tone` is a `Badge` tone). `null` or `''` clears it. |
| `open` | Whether the widget is unfolded. |

A mount widget uses `ctx.poll` instead of `setInterval`, so a folded widget stops polling and no timer outlives it. A subscription made after teardown is undone at once, so an async `mount` that finishes late leaks nothing.

### Widgets on a phone

At 700px and narrower a session page has a bottom tab bar, Terminal and Widgets. The Widgets tab shows the widget host full screen with the same fold state, and its label carries the Needs-me open count. The widgets cover the terminal and never hide it with `display:none`, because a zero-size terminal frame would resize the shared session. On a PM page the same tab joins Needs me, Children, Graph and Terminal. On a work manager's page, Board takes the Children tab's place; the board's **All children** button opens the rail.
