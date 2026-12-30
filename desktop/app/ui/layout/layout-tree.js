// The layout's tree: panes and splits, the edits on them and their geometry. Pure data, no DOM.
export const MAX_PANES = 16;
export const MIN_RATIO = 0.1;
export const MAX_RATIO = 0.9;

const EPSILON = 1e-9;

/** A session is known by its gateway and uid; a name can pass to another session. */
export const sessionKey = ({gateway, uid}) => JSON.stringify([gateway, uid]);

export const isObject = (value) => !!value && typeof value === 'object' && !Array.isArray(value);

/** A session from the page, keeping only the fields the file holds; null when it can't be used. */
export function copySession(value) {
  if (!isObject(value)) return null;
  const {gateway, uid, title} = value;
  if (typeof gateway !== 'string' || gateway === '') return null;
  if (typeof uid !== 'string' || uid === '') return null;
  return {gateway, uid, title: typeof title === 'string' ? title : ''};
}

/** A random id, added to USED, so ids never say what they are and are never reused while in the layout. */
export function newId(used) {
  for (;;) {
    const id = Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 7);
    if (used.has(id)) continue;
    used.add(id);
    return id;
  }
}

/** Every pane in tree order. */
export function panesOf(node, out = []) {
  if (node.kind === 'pane') out.push(node);
  else {
    panesOf(node.first, out);
    panesOf(node.second, out);
  }
  return out;
}

/** Every split in tree order. */
export function splitsOf(node, out = []) {
  if (node.kind === 'split') {
    out.push(node);
    splitsOf(node.first, out);
    splitsOf(node.second, out);
  }
  return out;
}

export const firstPaneId = (node) => panesOf(node)[0].id;

export const paneById = (node, paneId) => panesOf(node).find((pane) => pane.id === paneId) ?? null;

/** Replaces the pane with PANEID by what UPDATE returns. CHANGED says whether the tree is a new object. */
export function updatePane(root, paneId, update) {
  if (root.kind === 'pane') {
    if (root.id !== paneId) return {node: root, changed: false};
    const node = update(root);
    return {node, changed: node !== root};
  }
  const first = updatePane(root.first, paneId, update);
  if (first.changed) return {node: {...root, first: first.node}, changed: true};
  const second = updatePane(root.second, paneId, update);
  if (second.changed) return {node: {...root, second: second.node}, changed: true};
  return {node: root, changed: false};
}

/** Replaces the split with SPLITID by what UPDATE returns. */
export function updateSplit(root, splitId, update) {
  if (root.kind === 'pane') return {node: root, changed: false};
  if (root.id === splitId) {
    const node = update(root);
    return {node, changed: node !== root};
  }
  const first = updateSplit(root.first, splitId, update);
  if (first.changed) return {node: {...root, first: first.node}, changed: true};
  const second = updateSplit(root.second, splitId, update);
  if (second.changed) return {node: {...root, second: second.node}, changed: true};
  return {node: root, changed: false};
}

/**
 * Removes the pane from the tree. A split with one child left is replaced by that child. NODE is null when the
 * pane was the whole tree; SIBLING is the subtree that took its place.
 */
export function removeLeaf(root, paneId) {
  if (root.kind === 'pane') {
    if (root.id !== paneId) return {node: root, removed: false, sibling: null};
    return {node: null, removed: true, sibling: null};
  }
  const first = removeLeaf(root.first, paneId);
  if (first.removed) {
    if (first.node === null) return {node: root.second, removed: true, sibling: root.second};
    return {node: {...root, first: first.node}, removed: true, sibling: first.sibling};
  }
  const second = removeLeaf(root.second, paneId);
  if (second.removed) {
    if (second.node === null) return {node: root.first, removed: true, sibling: root.first};
    return {node: {...root, second: second.node}, removed: true, sibling: second.sibling};
  }
  return {node: root, removed: false, sibling: null};
}

/** Empties every pane of KEY's session. */
export function clearSession(root, key) {
  if (root.kind === 'pane') {
    if (!root.session || sessionKey(root.session) !== key) return {node: root, changed: false};
    return {node: {...root, session: null}, changed: true};
  }
  const first = clearSession(root.first, key);
  if (first.changed) return {node: {...root, first: first.node}, changed: true};
  const second = clearSession(root.second, key);
  if (second.changed) return {node: {...root, second: second.node}, changed: true};
  return {node: root, changed: false};
}

/** Swaps the two leaves in one tree, ids included, keeping every split where it is. */
export function swapLeaves(root, firstId, secondId) {
  const first = paneById(root, firstId);
  const second = paneById(root, secondId);
  if (!first || !second) return root;
  return swapNodes(root, first, second);
}

function swapNodes(node, first, second) {
  if (node === first) return second;
  if (node === second) return first;
  if (node.kind === 'pane') return node;
  const left = swapNodes(node.first, first, second);
  const right = swapNodes(node.second, first, second);
  if (left === node.first && right === node.second) return node;
  return {...node, first: left, second: right};
}

/** The shares of the tree's panes: [{id, x, y, width, height}], in tree order. */
export function treeRects(root) {
  const boxes = [];
  geometry(root, 0, 0, 1, 1, boxes, null);
  return boxes;
}

/** The lines between the tree's splits: [{id, axis, x, y, length}], in tree order. */
export function treeBorders(root) {
  const lines = [];
  geometry(root, 0, 0, 1, 1, null, lines);
  return lines;
}

function geometry(node, x, y, width, height, boxes, lines) {
  if (node.kind === 'pane') {
    boxes?.push({id: node.id, x, y, width, height});
    return;
  }
  if (node.axis === 'row') {
    const firstWidth = width * node.ratio;
    lines?.push({id: node.id, axis: 'row', x: x + firstWidth, y, length: height});
    geometry(node.first, x, y, firstWidth, height, boxes, lines);
    geometry(node.second, x + firstWidth, y, width - firstWidth, height, boxes, lines);
    return;
  }
  const firstHeight = height * node.ratio;
  lines?.push({id: node.id, axis: 'column', x, y: y + firstHeight, length: width});
  geometry(node.first, x, y, width, firstHeight, boxes, lines);
  geometry(node.second, x, y + firstHeight, width, height - firstHeight, boxes, lines);
}

const near = (a, b) => Math.abs(a - b) < EPSILON;

const verticalOverlap = (a, b) => Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
const horizontalOverlap = (a, b) => Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);

/** The length of the edge A and B share when B is on the asked side of A, or 0. */
function sharedEdge(a, b, direction) {
  if (direction === 'left') return near(b.x + b.width, a.x) ? verticalOverlap(a, b) : 0;
  if (direction === 'right') return near(b.x, a.x + a.width) ? verticalOverlap(a, b) : 0;
  if (direction === 'up') return near(b.y + b.height, a.y) ? horizontalOverlap(a, b) : 0;
  if (direction === 'down') return near(b.y, a.y + a.height) ? horizontalOverlap(a, b) : 0;
  return 0;
}

/**
 * The pane next to PANEID in DIRECTION among the tab's visible panes. The longest shared edge wins; on a tie
 * the first in tree order stays.
 */
export function neighbourOf(visible, paneId, direction) {
  const from = visible.find((box) => box.id === paneId);
  if (!from) return null;
  let best = null;
  let bestLength = 0;
  for (const box of visible) {
    if (box.id === paneId) continue;
    const length = sharedEdge(from, box, direction);
    if (length > bestLength + EPSILON) {
      best = box.id;
      bestLength = length;
    }
  }
  return best;
}
