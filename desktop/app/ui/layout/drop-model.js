// Where a dragged pane or session lands, and what that does to the layout. No DOM, so node tests cover it.
import {closePane, focusPane, movePane, open, split} from './layout-model.js';
import {isEmptyPane, paneById, panesOf, sessionKey} from './layout-tree.js';

/** The share of a pane's width or height that counts as its side. */
const EDGE = 0.25;

/** 'left', 'right', 'top', 'bottom' or 'center': where X, Y is in BOX. */
export function zoneOf(box, x, y) {
  const acrossShare = (x - box.left) / box.width;
  const downShare = (y - box.top) / box.height;
  const sides = [
    ['left', acrossShare],
    ['right', 1 - acrossShare],
    ['top', downShare],
    ['bottom', 1 - downShare],
  ];
  const [side, distance] = sides.sort((a, b) => a[1] - b[1])[0];
  return distance < EDGE ? side : 'center';
}

/** The part of BOX that a drop on ZONE would take. */
export function areaOf({left, top, width, height}, zone) {
  const halfWidth = width / 2;
  const halfHeight = height / 2;
  const areas = {
    left: {left, top, width: halfWidth, height},
    right: {left: left + halfWidth, top, width: halfWidth, height},
    top: {left, top, width, height: halfHeight},
    bottom: {left, top: top + halfHeight, width, height: halfHeight},
  };
  return areas[zone] ?? {left, top, width, height};
}

function findPane(layout, matches) {
  for (const tab of layout.tabs) {
    const pane = panesOf(tab.root).find(matches);
    if (pane) return {tab, pane};
  }
  return null;
}

/** The pane that holds what is dragged, or null for a session that has none. */
function sourcePane(layout, source) {
  if (source.kind === 'pane') return findPane(layout, (pane) => pane.id === source.paneId)?.pane ?? null;
  const key = sessionKey(source.session);
  return findPane(layout, (pane) => pane.session && sessionKey(pane.session) === key)?.pane ?? null;
}

/** A session without a pane: it splits TARGET at a side, or takes its place, but never a browser's. */
function dropSession(layout, session, targetId, zone) {
  if (zone !== 'center') return split(layout, targetId, zone, session);
  return open(focusPane(layout, targetId), session);
}

function dropOnPane(layout, source, targetId, zone) {
  if (!findPane(layout, (pane) => pane.id === targetId)) return layout;
  const moving = sourcePane(layout, source);
  if (moving) return movePane(layout, moving.id, targetId, zone);
  return source.kind === 'session' ? dropSession(layout, source.session, targetId, zone) : layout;
}

/**
 * What fills an empty pane takes its place: a pane swaps with it and the empty one, now where the pane was,
 * closes. Swapping can't hit a tab's pane limit, as splitting the empty one first could.
 */
function fill(layout, source, holeId) {
  const moving = sourcePane(layout, source);
  if (!moving) return source.kind === 'session' ? dropSession(layout, source.session, holeId, 'center') : layout;
  const swapped = movePane(layout, moving.id, holeId, 'center');
  return swapped === layout ? layout : closePane(swapped, holeId);
}

/** The tab's empty focused pane goes away, so that what is dropped on the tab fills its place. */
function dropOnTab(layout, source, tabId) {
  const tab = layout.tabs.find((each) => each.id === tabId);
  if (!tab) return layout;
  const moving = sourcePane(layout, source);
  if (moving && paneById(tab.root, moving.id)) return layout;
  const target = paneById(tab.root, tab.focus);
  const next = dropOnPane(layout, source, target.id, 'right');
  return next === layout || !isEmptyPane(target) ? next : closePane(next, target.id);
}

/**
 * SOURCE is {kind: 'pane', paneId} or {kind: 'session', session}; TARGET is {kind: 'pane', paneId, zone} or
 * {kind: 'tab', tabId}. Gives the same layout when nothing would change.
 */
export function applyDrop(layout, source, target) {
  if (target.kind === 'tab') return dropOnTab(layout, source, target.tabId);
  const pane = findPane(layout, (each) => each.id === target.paneId)?.pane;
  // An empty pane has no sides worth keeping: whatever lands on it fills it.
  if (pane && isEmptyPane(pane)) return fill(layout, source, pane.id);
  return dropOnPane(layout, source, target.paneId, target.zone);
}
