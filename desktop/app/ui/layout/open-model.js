// Opening a listed session into the layout. No DOM, so node tests cover it.
import {findSession} from '../sidebar/sidebar-model.js';
import {closeTab, newTab, openTree} from './layout-model.js';

/** The layout's copy of what a gateway lists, or null when it doesn't list it. */
export function savedOf(gateways, key) {
  const found = findSession(gateways, key);
  return found && {gateway: found.gateway, uid: found.uid, title: found.title || found.name};
}

/** Nothing was opened yet: one tab with one empty pane. */
export const isUntouched = ({tabs}) => tabs.length === 1 && tabs[0].root.kind === 'pane' && !tabs[0].root.session;

/** AFTER without the empty tab that BEFORE started as. */
const instead = (before, after) => (isUntouched(before) ? closeTab(after, before.tabs[0].id) : after);

export function inNewTab(layout, gateways, key) {
  const session = savedOf(gateways, key);
  return session ? instead(layout, newTab(layout, session)) : layout;
}

/** The agents that sit under the session of KEY, as the sidebar shows them. */
function childKeys(gateways, {gateway, uid}) {
  const nodes = gateways.find((each) => each.gateway === gateway)?.nodes ?? [];
  const names = nodes.find((node) => node.uid === uid)?.children ?? [];
  return names
    .map((name) => nodes.find((node) => node.name === name))
    .filter((node) => node && !node.parent_gone && node.kind !== 'shell')
    .map((node) => ({gateway, uid: node.uid}));
}

/** A new tab with the PM of KEY on the left and its children stacked on the right. */
export function withChildren(layout, gateways, key) {
  const pm = savedOf(gateways, key);
  if (!pm) return layout;
  const children = childKeys(gateways, key).map((child) => savedOf(gateways, child));
  return instead(layout, openTree(layout, pm, children));
}
