// Opening a listed session into the layout. No DOM, so node tests cover it.
import {findSession} from '../sidebar/sidebar-model.js';
import {currentTab} from './commands.js';
import {closeTab, newTab, openTree, split} from './layout-model.js';
import {isEmptyPane} from './layout-tree.js';

/** The layout's copy of what a gateway lists, or null when it doesn't list it. */
export function savedOf(gateways, key) {
  const found = findSession(gateways, key);
  return found && {gateway: found.gateway, uid: found.uid, title: found.title || found.name};
}

const isEmptyTab = ({root}) => root.kind === 'pane' && isEmptyPane(root);

/** Nothing was opened yet: one tab with one empty pane. */
export const isUntouched = ({tabs}) => tabs.length === 1 && isEmptyTab(tabs[0]);

/**
 * AFTER, which ends in a new tab, without the empty tab that BEFORE started as, or the one that taking a
 * session into the new tab left empty. The model keeps a last tab, so it can't remove that one itself. An
 * empty tab that the user made stays.
 */
function instead(before, after) {
  const made = new Set(isUntouched(before) ? [] : before.tabs.filter(isEmptyTab).map((tab) => tab.id));
  const leftovers = after.tabs.slice(0, -1).filter((tab) => isEmptyTab(tab) && !made.has(tab.id));
  return leftovers.reduce((layout, tab) => closeTab(layout, tab.id), after);
}

export function inNewTab(layout, gateways, key) {
  const session = savedOf(gateways, key);
  return session ? instead(layout, newTab(layout, session)) : layout;
}

/** KEY opens in a new pane to the right of the focused one. */
export function inSplit(layout, gateways, key) {
  const session = savedOf(gateways, key);
  return session ? split(layout, currentTab(layout).focus, 'right', session) : layout;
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
