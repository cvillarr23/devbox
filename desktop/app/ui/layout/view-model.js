// Which terminals the page keeps for a layout, and the titles the layout saves. No DOM, so node tests cover it.
import {focusedPane} from './commands.js';
import {onScreen, sessionKey} from './layout-model.js';
import {panesOf} from './layout-tree.js';

const panesIn = (layout) => layout.tabs.flatMap((tab) => panesOf(tab.root));
const keysIn = (layout) => sessionsIn(layout).map(sessionKey);

/** Whether the panes are drawn: not before the launch view is picked, nor under the Overview or Settings. */
export const panesShown = ({starting, view, settingsSection}) =>
  !starting && view === 'panes' && settingsSection === null;

/** The session of the current tab's focused pane, or null while the panes are not SHOWN. */
export const focusedSession = (layout, shown) => (shown && layout ? focusedPane(layout).session : null);

/** The sessions in a pane of any tab. */
export const sessionsIn = (layout) => panesIn(layout).flatMap((pane) => (pane.session ? [pane.session] : []));

/** The sessions of the panes in view. */
export function onScreenSessions(layout) {
  const shown = new Set(onScreen(layout));
  return panesIn(layout)
    .filter((pane) => shown.has(pane.id) && pane.session)
    .map((pane) => pane.session);
}

/** KEPT, the sessions that have a terminal, with those of SHOWN that have none yet. */
export function keptWith(kept, shown) {
  const has = new Set(kept.map(sessionKey));
  const added = shown.filter((session) => !has.has(sessionKey(session)));
  return added.length ? [...kept, ...added] : kept;
}

/** KEPT without the sessions of KEYS. */
export function keptWithout(kept, keys) {
  const left = kept.filter((session) => !keys.includes(sessionKey(session)));
  return left.length === kept.length ? kept : left;
}

/** The sessions that were in a pane of BEFORE and are in none of AFTER. */
export function removedKeys(before, after) {
  const stay = new Set(keysIn(after));
  return keysIn(before).filter((key) => !stay.has(key));
}

function retitledNode(node, titleOf) {
  if (node.kind === 'pane') {
    const title = node.session && titleOf(node.session);
    return title && title !== node.session.title ? {...node, session: {...node.session, title}} : node;
  }
  const first = retitledNode(node.first, titleOf);
  const second = retitledNode(node.second, titleOf);
  return first === node.first && second === node.second ? node : {...node, first, second};
}

/** LAYOUT with the title TITLEOF gives each session now; null keeps the saved one. */
export function retitled(layout, titleOf) {
  const tabs = layout.tabs.map((tab) => {
    const root = retitledNode(tab.root, titleOf);
    return root === tab.root ? tab : {...tab, root};
  });
  return tabs.every((tab, at) => tab === layout.tabs[at]) ? layout : {...layout, tabs};
}
