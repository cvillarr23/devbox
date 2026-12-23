---
applyTo: "app/web/**"
---

# Web UI review instructions

The dashboard is Preact with htm tagged templates. It has no build step. Shared components and tokens live in `app/web/ui/`, and the rules are in `docs/design/ui.md`. Widgets live in `app/web/widgets/`, and `widget-host.js` hosts them.

## Async state

- **Superseded responses.** Polls, watches, refreshes after a write, retries and scope changes can overlap. An older response that lands last must not overwrite newer state. Look for a request ticket, or the highest accepted `rev`, checked before every state update. Refresh paths outside `usePoll` (kill, reconnect, create) need the same guard. (#383, #388, #421, #426, #427, #429, #439)
- **Stale captured callbacks.** A completion handler must call the latest `reload`, not one captured when it was submitted. (#427)
- **Work after fold or teardown.** A folded or unmounted widget must stop everything: polls, retry timers, `ErrorRetry` countdowns, queued poll-chain callbacks and follow-up reads. Recheck "disposed, open and visible" inside the queued callback, not only before queueing it. A disposed context's subscribe is a no-op. (#421, #425, #426, #427)
- **Final saves.** A debounced save must flush on teardown, and an in-flight PUT must not drop a newer edit. Retry timers must not re-arm after dispose. (#425)
- **Initial load before polling.** Start `ctx.poll` only after the first load. Otherwise a poll can race the load and clear a dirty draft. (#439)

## Failure paths

- **`ctx.api()` and `fetch()` reject on network failure.** They do not return an error status. Catch the rejection, show the error, re-enable the control and offer a retry. A watcher that already recorded a revision will not call `load` again, so the widget must retry by itself. (#374, #388, #427, #430)
- **Do not remove the retry with the data.** An error state must keep the refresh or retry action. (#430)
- **Report success only on success.** Show "Copied" only after the copy succeeded. (#421, #439)
- **Guard repeat submissions** while a destructive or long action is in flight. Disable or serialize overlapping edits to the same setting. (#430)

## Design system

- **Overridable components** (`session-card`, `status-badge`, `pr-badge`, the widget shell) render through `registry.get(name)`, including when nested in another component. (#421, #429)
- **Shared tokens only.** `--warn`, `--panel` and `--border` are legacy aliases that exist only on some pages. Use the tokens from `ui/theme/tokens.css`. (#429, #439)
- **No one-off widget DOM or CSS** when a shared component exists. Pages migrated to the framework lose their old stylesheet rules, so check what they relied on. (#429, #430)

## Phone layout

- **Overflow at 380px.** Long `pre` and code lines, toolbars and grid columns must not widen the page. Use `minmax(0, 1fr)` for grid columns that hold Markdown or code. Wrap or scroll command blocks. (#421, #427, #430)
- **Tab and `inert` state.** The phone Terminal, Widgets and Browser tabs must stay consistent across breakpoint changes and panel switches. A covered terminal must not take focus or input. Clear `inert` before calling `focusTerminal()`. (#434)
- **Same data as desktop.** A phone layout must keep menus, blockers and notes, not drop them. (#429)

## Accessibility and events

- **Accessible names.** Every checkbox is named by its item's text. A decorative dot needs a text state alongside it. Field errors use `aria-describedby` and `aria-invalid`. Failed saves are announced through `role="alert"`. Headings keep their levels. (#388, #389, #421, #425, #429, #430)
- **Clickable rows.** Clicks on nested links, buttons, checks and menus must not also trigger the row action. Do not put `role="button"` on a container that holds other controls. (#421, #426, #429)
- **Focus.** Modals move focus in, trap it and restore it on close. Escape closes only the topmost popup. Embedded terminals must not steal focus on load or reconnect. (#421, #438)

## Misc

- **Name-keyed objects.** Group by session name with a `Map`, because names like `constructor` and `__proto__` are valid. (#388)
- **Keyed lists.** Reconcile cards by ID so that unrelated updates keep the DOM nodes, focus and drafts. (#438)
