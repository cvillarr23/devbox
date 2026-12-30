// The window's layout as data: tabs, splits, panes, the operations on them and the file's parser.
// Pure functions: no DOM and no Tauri. Each returns a new layout, or the same one when it can't be done.
import {
  MAX_PANES,
  MAX_RATIO,
  MIN_RATIO,
  copyBrowser,
  copySession,
  firstPaneId,
  isEmptyPane,
  isObject,
  neighbourOf,
  newId,
  paneById,
  panesOf,
  removeLeaf,
  sessionKey,
  swapLeaves,
  treeBorders,
  treeRects,
  updatePane,
  updateSplit,
} from './layout-tree.js';

export {sessionKey} from './layout-tree.js';

const SIDES = {
  left: {axis: 'row', before: true},
  right: {axis: 'row', before: false},
  top: {axis: 'column', before: true},
  bottom: {axis: 'column', before: false},
};

const clampRatio = (ratio) => Math.min(MAX_RATIO, Math.max(MIN_RATIO, ratio));

const currentTab = (layout) => layout.tabs.find((tab) => tab.id === layout.current) ?? layout.tabs[0] ?? null;

function usedIdsOf(layout) {
  const ids = new Set();
  const walk = (node) => {
    ids.add(node.id);
    if (node.kind === 'split') {
      walk(node.first);
      walk(node.second);
    }
  };
  for (const tab of layout.tabs) {
    ids.add(tab.id);
    walk(tab.root);
  }
  return ids;
}

function findPaneInLayout(layout, paneId) {
  for (const tab of layout.tabs) {
    const pane = paneById(tab.root, paneId);
    if (pane) return {tab, pane};
  }
  return null;
}

function findSessionInLayout(layout, key) {
  for (const tab of layout.tabs) {
    const pane = panesOf(tab.root).find((each) => each.session && sessionKey(each.session) === key);
    if (pane) return {tab, pane};
  }
  return null;
}

/** The {tab, pane} that shows the browser of GATEWAY, or null. */
export function browserPane(layout, gateway) {
  for (const tab of layout.tabs) {
    const pane = panesOf(tab.root).find((each) => each.browser?.gateway === gateway);
    if (pane) return {tab, pane};
  }
  return null;
}

function withTab(layout, tab) {
  const tabs = layout.tabs.map((each) => (each.id === tab.id ? tab : each));
  return {...layout, tabs};
}

function emptyLayout() {
  const used = new Set();
  const paneId = newId(used);
  const tabId = newId(used);
  return {
    version: 1,
    tabs: [{id: tabId, root: {kind: 'pane', id: paneId, session: null}, focus: paneId, zoomed: null}],
    current: tabId,
  };
}

const zoomedPane = (tab) => (tab.zoomed ? paneById(tab.root, tab.zoomed) : null);

/**
 * Goes to the session's tab and pane if it has one; else puts it in the current tab's focused pane. A browser
 * in that pane stays, and the session goes beside it.
 */
export function open(layout, session) {
  const wanted = copySession(session);
  if (!wanted) return layout;
  const existing = findSessionInLayout(layout, sessionKey(wanted));
  if (existing) return focusPane(layout, existing.pane.id);
  const tab = currentTab(layout);
  if (!tab) return layout;
  const focused = paneById(tab.root, tab.focus) ?? panesOf(tab.root)[0];
  if (!focused) return layout;
  if (focused.browser) return beside(layout, focused.id, {session: wanted});
  const root = updatePane(tab.root, focused.id, (pane) => ({...pane, session: wanted})).node;
  return withTab(layout, {...tab, root});
}

/** Goes to the browser of GATEWAY if a pane shows it; else it fills the focused pane or goes beside it. */
export function openBrowser(layout, gateway) {
  const browser = copyBrowser({gateway});
  if (!browser) return layout;
  const existing = browserPane(layout, gateway);
  if (existing) return focusPane(layout, existing.pane.id);
  const tab = currentTab(layout);
  const focused = tab && paneById(tab.root, tab.focus);
  if (!focused) return layout;
  if (!isEmptyPane(focused)) return beside(layout, focused.id, {browser});
  const root = updatePane(tab.root, focused.id, (pane) => ({...pane, browser})).node;
  return withTab(layout, {...tab, root});
}

/** A pane that shows a session or a browser, or nothing. Only a browser's has the field `browser`. */
const paneWith = (id, {session = null, browser = null}) =>
  browser ? {kind: 'pane', id, session: null, browser} : {kind: 'pane', id, session};

/** CONTENT, which no pane has yet, to the right of PANEID, or in a new tab when this one is full. */
function beside(layout, paneId, content) {
  const {tab} = findPaneInLayout(layout, paneId);
  if (panesOf(tab.root).length >= MAX_PANES) return inOwnTab(layout, content);
  const used = usedIdsOf(layout);
  return placePane(layout, paneId, 'right', paneWith(newId(used), content), used);
}

function inOwnTab(layout, content) {
  const used = usedIdsOf(layout);
  const pane = paneWith(newId(used), content);
  const tab = {id: newId(used), root: pane, focus: pane.id, zoomed: null};
  return {...layout, tabs: [...layout.tabs, tab], current: tab.id};
}

/** A new pane at SIDE of PANEID, half its size, holding SESSION and the focus. */
export function split(layout, paneId, side, session = null) {
  const place = SIDES[side];
  const original = findPaneInLayout(layout, paneId);
  if (!place || !original) return layout;

  const wanted = session == null ? null : copySession(session);
  const existing = wanted ? findSessionInLayout(layout, sessionKey(wanted)) : null;
  if (existing?.pane.id === paneId) return layout;
  const base = existing ? closePane(layout, existing.pane.id) : layout;
  const found = findPaneInLayout(base, paneId);
  if (!found || panesOf(found.tab.root).length >= MAX_PANES) return layout;
  const used = usedIdsOf(base);
  const newPane = {kind: 'pane', id: newId(used), session: wanted};
  return placePane(base, paneId, side, newPane, used);
}

/** Splits TARGETID with MOVING at SIDE, gives MOVING the focus and ends the tab's zoom. */
function placePane(layout, targetId, side, moving, used) {
  const found = findPaneInLayout(layout, targetId);
  const place = SIDES[side];
  if (!found || !place) return layout;
  const target = found.pane;
  const node = {
    kind: 'split',
    id: newId(used),
    axis: place.axis,
    ratio: 0.5,
    first: place.before ? moving : target,
    second: place.before ? target : moving,
  };
  const root = updatePane(found.tab.root, targetId, () => node).node;
  const tab = {...found.tab, root, focus: moving.id, zoomed: null};
  return {...withTab(layout, tab), current: tab.id};
}

/** Removes PANEID: the neighbour fills its space and takes the focus. */
export function closePane(layout, paneId) {
  const found = findPaneInLayout(layout, paneId);
  if (!found) return layout;
  const {tab} = found;
  const removed = removeLeaf(tab.root, paneId);
  if (!removed.removed) return layout;

  if (removed.node === null) return closeLastPane(layout, tab);
  const focus = tab.focus === paneId ? firstPaneId(removed.sibling) : tab.focus;
  return withTab(layout, {...tab, root: removed.node, focus, zoomed: null});
}

/** The tab's only pane is gone: the last tab becomes empty, any other tab closes. */
function closeLastPane(layout, tab) {
  if (layout.tabs.length === 1) {
    const used = usedIdsOf(layout);
    const pane = {kind: 'pane', id: newId(used), session: null};
    const updated = {...tab, root: pane, focus: pane.id, zoomed: null};
    return {...layout, tabs: [updated], current: tab.id};
  }
  const index = layout.tabs.findIndex((each) => each.id === tab.id);
  const tabs = layout.tabs.filter((each) => each.id !== tab.id);
  const current = layout.current === tab.id ? (layout.tabs[index + 1] ?? layout.tabs[index - 1]).id : layout.current;
  return {...layout, tabs, current};
}

/** Takes PANEID out and splits TARGETID with it, also over tabs; `center` swaps the two. */
export function movePane(layout, paneId, targetId, side) {
  if (paneId === targetId) return layout;
  if (side !== 'center' && !SIDES[side]) return layout;
  const source = findPaneInLayout(layout, paneId);
  const target = findPaneInLayout(layout, targetId);
  if (!source || !target) return layout;
  if (side === 'center') return swapPanes(layout, source, target);
  if (source.tab.id !== target.tab.id && panesOf(target.tab.root).length >= MAX_PANES) return layout;
  return moveToSide(layout, source, target, side);
}

function moveToSide(layout, source, target, side) {
  const base = closePane(layout, source.pane.id);
  const used = usedIdsOf(base);
  return placePane(base, target.pane.id, side, source.pane, used);
}

function swapPanes(layout, source, target) {
  if (source.tab.id === target.tab.id) {
    const root = swapLeaves(source.tab.root, source.pane.id, target.pane.id);
    const tab = {...source.tab, root, focus: source.pane.id, zoomed: null};
    return {...withTab(layout, tab), current: tab.id};
  }
  const sourceRoot = updatePane(source.tab.root, source.pane.id, () => target.pane).node;
  const targetRoot = updatePane(target.tab.root, target.pane.id, () => source.pane).node;
  const sourceFocus = source.tab.focus === source.pane.id ? target.pane.id : source.tab.focus;
  const sourceTab = {...source.tab, root: sourceRoot, focus: sourceFocus, zoomed: null};
  const targetTab = {...target.tab, root: targetRoot, focus: source.pane.id, zoomed: null};
  return {...withTab(withTab(layout, sourceTab), targetTab), current: targetTab.id};
}

/** Sets a split's ratio, kept within 0.1 to 0.9. */
export function resize(layout, splitId, ratio) {
  if (!Number.isFinite(ratio)) return layout;
  const kept = clampRatio(ratio);
  for (const tab of layout.tabs) {
    const fitted = updateSplit(tab.root, splitId, (node) => (node.ratio === kept ? node : {...node, ratio: kept}));
    if (!fitted.changed) continue;
    return withTab(layout, {...tab, root: fitted.node});
  }
  return layout;
}

/** Focuses the pane and shows its tab. A zoom on another pane ends so the focus is in view. */
export function focusPane(layout, paneId) {
  const found = findPaneInLayout(layout, paneId);
  if (!found) return layout;
  const {tab} = found;
  const zoomed = tab.zoomed === paneId ? tab.zoomed : null;
  if (layout.current === tab.id && tab.focus === paneId && tab.zoomed === zoomed) return layout;
  return {...withTab(layout, {...tab, focus: paneId, zoomed}), current: tab.id};
}

/** The pane next to PANEID in DIRECTION, or null. */
export function neighbour(layout, paneId, direction) {
  const found = findPaneInLayout(layout, paneId);
  if (!found) return null;
  return neighbourOf(rects(found.tab), paneId, direction);
}

/** Shows the pane alone, or all again. */
export function toggleZoom(layout, paneId) {
  const found = findPaneInLayout(layout, paneId);
  if (!found) return layout;
  const {tab} = found;
  const zoomed = tab.zoomed === paneId ? null : paneId;
  if (layout.current === tab.id && tab.focus === paneId && tab.zoomed === zoomed) return layout;
  return {...withTab(layout, {...tab, focus: paneId, zoomed}), current: tab.id};
}

/** A new tab with one pane, holding SESSION when one is given. */
export function newTab(layout, session = null) {
  const wanted = session == null ? null : copySession(session);
  const existing = wanted ? findSessionInLayout(layout, sessionKey(wanted)) : null;
  return inOwnTab(existing ? closePane(layout, existing.pane.id) : layout, {session: wanted});
}

/** Moves the browser of GATEWAY from its pane to a new tab. */
export function browserToNewTab(layout, gateway) {
  const existing = browserPane(layout, gateway);
  if (!existing) return layout;
  return inOwnTab(closePane(layout, existing.pane.id), {browser: existing.pane.browser});
}

/** Closes the tab; the current tab becomes the one after it, else the one before. */
export function closeTab(layout, tabId) {
  const index = layout.tabs.findIndex((tab) => tab.id === tabId);
  if (index === -1 || layout.tabs.length === 1) return layout;
  const tabs = layout.tabs.filter((tab) => tab.id !== tabId);
  const next = layout.tabs[index + 1] ?? layout.tabs[index - 1];
  const current = layout.current === tabId ? next.id : layout.current;
  return {...layout, tabs, current};
}

export function showTab(layout, tabId) {
  if (layout.current === tabId || !layout.tabs.some((tab) => tab.id === tabId)) return layout;
  return {...layout, current: tabId};
}

/** Moves the tab to TOINDEX, kept within the tabs. */
export function moveTab(layout, tabId, toIndex) {
  if (!Number.isFinite(toIndex)) return layout;
  const index = layout.tabs.findIndex((tab) => tab.id === tabId);
  if (index === -1) return layout;
  const to = Math.min(layout.tabs.length - 1, Math.max(0, Math.trunc(toIndex)));
  if (to === index) return layout;
  const tabs = [...layout.tabs];
  const [tab] = tabs.splice(index, 1);
  tabs.splice(to, 0, tab);
  return {...layout, tabs};
}

/** A new tab: the PM on the left, half the width, and its first 15 children stacked on the right. */
export function openTree(layout, pm, children = []) {
  const list = Array.isArray(children) ? children.slice(0, MAX_PANES - 1) : [];
  const sessions = [copySession(pm), ...list.map(copySession)];
  const base = closeListedSessions(layout, sessions);
  const unique = uniqueSessions(sessions);
  const used = usedIdsOf(base);
  const pmPane = {kind: 'pane', id: newId(used), session: unique[0]};
  const childPanes = unique.slice(1).map((session) => ({kind: 'pane', id: newId(used), session}));
  const root = childPanes.length
    ? {kind: 'split', id: newId(used), axis: 'row', ratio: 0.5, first: pmPane, second: stacked(childPanes, used)}
    : pmPane;
  const tab = {id: newId(used), root, focus: pmPane.id, zoomed: null};
  return {...base, tabs: [...base.tabs, tab], current: tab.id};
}

function closeListedSessions(layout, sessions) {
  let base = layout;
  const closed = new Set();
  for (const session of sessions) {
    if (!session) continue;
    const key = sessionKey(session);
    if (closed.has(key)) continue;
    closed.add(key);
    const existing = findSessionInLayout(base, key);
    if (existing) base = closePane(base, existing.pane.id);
  }
  return base;
}

/** The sessions in order, a later copy of an earlier one left empty. */
function uniqueSessions(sessions) {
  const seen = new Set();
  return sessions.map((session) => {
    if (!session) return null;
    const key = sessionKey(session);
    if (seen.has(key)) return null;
    seen.add(key);
    return session;
  });
}

/** Equal heights: a split's ratio is its share of the panes below it. */
function stacked(panes, used) {
  if (panes.length === 1) return panes[0];
  const half = Math.floor(panes.length / 2);
  return {
    kind: 'split',
    id: newId(used),
    axis: 'column',
    ratio: half / panes.length,
    first: stacked(panes.slice(0, half), used),
    second: stacked(panes.slice(half), used),
  };
}

/** The panes' shares of the tab from the top left. A zoomed pane is alone and fills all. */
export function rects(tab) {
  const zoomed = zoomedPane(tab);
  if (zoomed) return [{id: zoomed.id, x: 0, y: 0, width: 1, height: 1}];
  return treeRects(tab.root);
}

/** The lines between the tab's splits, for the page to draw what the user drags. */
export function borders(tab) {
  if (zoomedPane(tab)) return [];
  return treeBorders(tab.root);
}

/** The ids of the panes in view: the current tab's, or only the zoomed one. */
export function onScreen(layout) {
  const tab = currentTab(layout);
  if (!tab) return [];
  const zoomed = zoomedPane(tab);
  if (zoomed) return [zoomed.id];
  return panesOf(tab.root).map((pane) => pane.id);
}

/** The sessions to connect: on screen first, then in tab order, at most LIMIT. */
export function toConnect(layout, limit = 16) {
  const max = Number.isFinite(limit) ? Math.max(0, Math.trunc(limit)) : 16;
  const result = [];
  const seen = new Set();
  const add = (pane) => {
    if (!pane.session || result.length >= max) return;
    const key = sessionKey(pane.session);
    if (seen.has(key)) return;
    seen.add(key);
    const {gateway, uid, title} = pane.session;
    result.push({gateway, uid, title});
  };
  const tab = currentTab(layout);
  if (tab) {
    const zoomed = zoomedPane(tab);
    if (zoomed) add(zoomed);
    else panesOf(tab.root).forEach(add);
  }
  for (const each of layout.tabs) panesOf(each.root).forEach(add);
  return result;
}

/** A valid layout from what the file held, repaired where it can be, or a new empty one. */
export function parseLayout(value) {
  if (!isObject(value) || value.version !== 1 || !Array.isArray(value.tabs)) return emptyLayout();
  const usedIds = new Set();
  const seen = new Set();
  const tabs = [];
  for (const raw of value.tabs) {
    const tab = parseTab(raw, usedIds, seen);
    if (tab) tabs.push(tab);
  }
  if (!tabs.length) return emptyLayout();
  const current = tabs.some((tab) => tab.id === value.current) ? value.current : tabs[0].id;
  return {version: 1, tabs, current};
}

function parseTab(raw, usedIds, seen) {
  if (!isObject(raw) || !isFreshId(raw.id, usedIds)) return null;
  const ids = new Set(usedIds);
  ids.add(raw.id);
  const state = {ids, panes: 0};
  const root = parseNode(raw.root, state);
  if (!root) return null;
  const tree = dedupe(root, seen);
  const panes = panesOf(tree);
  const paneIds = new Set(panes.map((pane) => pane.id));
  const focus = paneIds.has(raw.focus) ? raw.focus : panes[0].id;
  const zoomed = paneIds.has(raw.zoomed) ? raw.zoomed : null;
  for (const id of ids) usedIds.add(id);
  return {id: raw.id, root: tree, focus, zoomed};
}

const isFreshId = (id, taken) => typeof id === 'string' && id !== '' && !taken.has(id);

function parseNode(raw, state) {
  if (!isObject(raw) || !isFreshId(raw.id, state.ids)) return null;
  state.ids.add(raw.id);
  if (raw.kind === 'pane') return parsePane(raw, state);
  if (raw.kind === 'split') return parseSplit(raw, state);
  return null;
}

function parsePane(raw, state) {
  state.panes += 1;
  if (state.panes > MAX_PANES) return null;
  const session = parseSession(raw.session);
  return paneWith(raw.id, {session, browser: session ? null : copyBrowser(raw.browser)});
}

function parseSplit(raw, state) {
  if (raw.axis !== 'row' && raw.axis !== 'column') return null;
  if (typeof raw.ratio !== 'number' || !Number.isFinite(raw.ratio)) return null;
  const first = parseNode(raw.first, state);
  const second = parseNode(raw.second, state);
  if (!first || !second) return null;
  return {kind: 'split', id: raw.id, axis: raw.axis, ratio: clampRatio(raw.ratio), first, second};
}

function parseSession(raw) {
  if (raw == null) return null;
  return copySession(raw);
}

/** What the pane shows, as a key for each session and browser. */
const contentKey = ({session, browser}) => (session ? sessionKey(session) : JSON.stringify([browser.gateway]));

/** The first pane with a session or a browser keeps it; later panes with the same one become empty. */
function dedupe(node, seen) {
  if (node.kind === 'pane') {
    if (isEmptyPane(node)) return node;
    const key = contentKey(node);
    if (seen.has(key)) return paneWith(node.id, {});
    seen.add(key);
    return node;
  }
  const first = dedupe(node.first, seen);
  const second = dedupe(node.second, seen);
  if (first === node.first && second === node.second) return node;
  return {...node, first, second};
}
