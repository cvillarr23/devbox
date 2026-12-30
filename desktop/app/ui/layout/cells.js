// What the page keeps mounted of the layout: a cell for each terminal, browser and empty pane.
import {currentTab} from './commands.js';
import {rects, sessionKey} from './layout-model.js';
import {isEmptyPane, panesOf} from './layout-tree.js';

/**
 * One per kept session, one per browser and one per empty pane in view, in an order that no change of the
 * layout moves. A browser's stays in every tab, because its screen would connect again.
 */
export function cellsOf(layout, kept) {
  const tab = currentTab(layout);
  const boxes = new Map(rects(tab).map((box) => [box.id, box]));
  const panes = layout.tabs.flatMap((each) => panesOf(each.root).map((pane) => ({tab: each, pane})));
  const bySession = new Map(
    panes.filter(({pane}) => pane.session).map((entry) => [sessionKey(entry.pane.session), entry]),
  );
  const cell = (key, entry, session) => ({
    key,
    session,
    browser: entry?.pane.browser,
    entry,
    box: boxes.get(entry?.pane.id),
    focused: entry?.tab === tab && tab.focus === entry.pane.id,
  });
  const terminals = kept.map((session) => {
    const entry = bySession.get(sessionKey(session));
    return cell(`s:${sessionKey(session)}`, entry, entry?.pane.session ?? session);
  });
  const browsers = panes
    .filter(({pane}) => pane.browser)
    .map((entry) => cell(`b:${entry.pane.browser.gateway}`, entry, null));
  const empty = panes
    .filter(({pane}) => boxes.has(pane.id) && isEmptyPane(pane))
    .map((entry) => cell(`p:${entry.pane.id}`, entry, null));
  return [...terminals, ...browsers, ...empty].sort((a, b) => a.key.localeCompare(b.key));
}
