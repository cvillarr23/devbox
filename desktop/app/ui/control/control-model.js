// What a script's request does to the layout. No DOM, so node tests cover it.
//
// A script works beside the user: unless it asks for the focus, the tab, the pane with the keyboard and the
// zoom stay as they are. Nothing here reaches a gateway, so a script can't act as the user.
import {focusedPane} from '../layout/commands.js';
import {closePane, focusPane, onScreen, sessionKey, split} from '../layout/layout-model.js';
import {panesOf} from '../layout/layout-tree.js';
import {inNewTab, isUntouched, savedOf} from '../layout/open-model.js';

const SIDES = {right: 'right', down: 'bottom'};

const refuse = (code, message) => ({error: {code, message}});

const allPanes = (layout) => layout.tabs.flatMap((tab) => panesOf(tab.root).map((pane) => ({tab, pane})));

const paneOf = (layout, id) => allPanes(layout).find(({pane}) => pane.id === id);

const paneWith = (layout, key) =>
  allPanes(layout).find(({pane}) => pane.session && sessionKey(pane.session) === sessionKey(key));

/** AFTER with the tab, focus and zoom of BEFORE, wherever they are still there. */
function undisturbed(before, after) {
  const tabs = after.tabs.map((tab) => {
    const old = before.tabs.find((each) => each.id === tab.id);
    const ids = new Set(panesOf(tab.root).map((pane) => pane.id));
    const focus = ids.has(old?.focus) ? old.focus : tab.focus;
    const zoomed = ids.has(old?.zoomed) ? old.zoomed : tab.zoomed;
    return {...tab, focus, zoomed};
  });
  const current = tabs.some((tab) => tab.id === before.current) ? before.current : after.current;
  return {...after, tabs, current};
}

/** A pane as the protocol has it. UNCOVERED is false while the Overview or Settings is in front. */
function described(layout, {tab, pane}, uncovered) {
  const visible = uncovered && !isUntouched(layout) && onScreen(layout).includes(pane.id);
  return {
    id: pane.id,
    tab: tab.id,
    session: pane.session,
    focused: focusedPane(layout).id === pane.id,
    on_screen: visible,
  };
}

/** A window that nothing was opened in shows no pane to split: the session takes its place. */
function placed(layout, gateways, key, place) {
  if (place === 'tab' || isUntouched(layout)) return inNewTab(layout, gateways, key);
  return split(layout, focusedPane(layout).id, SIDES[place], savedOf(gateways, key));
}

function openSession({layout, gateways, uncovered}, {gateway, uid, split: place, focus}) {
  const key = {gateway, uid};
  if (!savedOf(gateways, key)) return refuse('not-found', `no gateway lists a session with the uid ${uid}`);
  const existing = paneWith(layout, key);
  const opened = existing ? layout : placed(layout, gateways, key, place);
  const found = paneWith(opened, key);
  if (!found) return refuse('full', 'the tab has no room for another pane');
  const after = focus ? focusPane(opened, found.pane.id) : undisturbed(layout, opened);
  const pane = described(after, paneWith(after, key), uncovered || focus);
  return {layout: after, reveal: focus, result: {pane, existing: !!existing}};
}

function splitPane({layout, uncovered}, {pane: id, to}) {
  const target = id ?? focusedPane(layout).id;
  if (!paneOf(layout, target)) return refuse('not-found', `no pane has the id ${target}`);
  const after = split(layout, target, SIDES[to]);
  const added = allPanes(after).find(({pane}) => !paneOf(layout, pane.id));
  if (!added) return refuse('full', 'the tab has no room for another pane');
  const kept = undisturbed(layout, after);
  return {layout: kept, result: {pane: described(kept, paneOf(kept, added.pane.id), uncovered)}};
}

/** Only detaches: the session goes on. */
function close({layout}, {pane: id}) {
  if (!paneOf(layout, id)) return refuse('not-found', `no pane has the id ${id}`);
  return {layout: undisturbed(layout, closePane(layout, id)), result: {}};
}

const METHODS = {
  'session.open': openSession,
  'session.focus': (window, key) => openSession(window, {...key, split: 'tab', focus: true}),
  'pane.list': ({layout, uncovered}) => ({
    result: {panes: allPanes(layout).map((each) => described(layout, each, uncovered))},
  }),
  'pane.split': splitPane,
  'pane.close': close,
};

/**
 * What METHOD answers in WINDOW, {layout, gateways, uncovered}: {result} or {error}, with the LAYOUT after it,
 * and REVEAL when the panes must come into view.
 */
export function perform(window, {method, params}) {
  const run = Object.hasOwn(METHODS, method) ? METHODS[method] : null;
  if (!run) return {layout: window.layout, ...refuse('unknown-method', `unknown method: ${method}`)};
  if (!window.gateways) return {layout: window.layout, ...NOT_READY};
  return {layout: window.layout, ...run(window, params)};
}

export const NOT_READY = refuse('not-ready', 'the window has not loaded yet: try again');
