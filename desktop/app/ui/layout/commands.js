// What each of the layout's commands does, on the focused pane. No DOM, so node tests cover it.
import {
  browserToNewTab,
  closePane,
  focusPane,
  movePane,
  newTab,
  resize,
  showTab,
  split,
  toggleZoom,
} from './layout-model.js';
import {neighbourOf, paneById, panesOf, treeRects} from './layout-tree.js';

const RESIZE_STEP = 0.05;
const RESIZES = {
  left: {axis: 'row', by: -RESIZE_STEP},
  right: {axis: 'row', by: RESIZE_STEP},
  up: {axis: 'column', by: -RESIZE_STEP},
  down: {axis: 'column', by: RESIZE_STEP},
};

export const currentTab = (layout) => layout.tabs.find((tab) => tab.id === layout.current) ?? layout.tabs[0];

export const focusedPane = (layout) => paneById(currentTab(layout).root, currentTab(layout).focus);

/** By the splits and not by what is drawn, so that the keys work from a zoomed pane too. */
const neighbourOfFocus = (layout, direction) => {
  const tab = currentTab(layout);
  return neighbourOf(treeRects(tab.root), tab.focus, direction);
};

function focusTowards(layout, direction) {
  const next = neighbourOfFocus(layout, direction);
  return next ? focusPane(layout, next) : layout;
}

function swapTowards(layout, direction) {
  const next = neighbourOfFocus(layout, direction);
  return next ? movePane(layout, currentTab(layout).focus, next, 'center') : layout;
}

/** The split of AXIS closest above the pane, or null. */
function splitAround(node, paneId, axis) {
  if (node.kind === 'pane') return null;
  const child = [node.first, node.second].find((each) => paneById(each, paneId));
  if (!child) return null;
  return splitAround(child, paneId, axis) ?? (node.axis === axis ? node : null);
}

function resizeTowards(layout, direction) {
  const tab = currentTab(layout);
  const {axis, by} = RESIZES[direction];
  const around = splitAround(tab.root, tab.focus, axis);
  return around ? resize(layout, around.id, around.ratio + by) : layout;
}

/** The tab STEP places further, around at the ends. */
function stepTab(layout, step) {
  const {tabs} = layout;
  const at = tabs.indexOf(currentTab(layout));
  return showTab(layout, tabs[(at + step + tabs.length) % tabs.length].id);
}

/** The tab at INDEX from the left, if there is one. */
function tabAt(layout, index) {
  const tab = layout.tabs[index];
  return tab ? showTab(layout, tab.id) : layout;
}

/** Only a session or a browser that shares its tab has somewhere to go. */
function toNewTab(layout) {
  const {session, browser} = focusedPane(layout);
  if (panesOf(currentTab(layout).root).length === 1) return layout;
  if (browser) return browserToNewTab(layout, browser.gateway);
  return session ? newTab(layout, session) : layout;
}

const COMMANDS = {
  split: (layout, to) => split(layout, currentTab(layout).focus, to),
  close: (layout) => closePane(layout, currentTab(layout).focus),
  zoom: (layout) => toggleZoom(layout, currentTab(layout).focus),
  focus: focusTowards,
  swap: swapTowards,
  resize: resizeTowards,
  tab: stepTab,
  'tab-to': tabAt,
  'new-tab': (layout) => newTab(layout),
  'to-new-tab': toNewTab,
};

/** The layout after COMMAND {name, to?}, or the same one when it can't be done. */
export const run = (layout, {name, to}) => (COMMANDS[name] ? COMMANDS[name](layout, to) : layout);
