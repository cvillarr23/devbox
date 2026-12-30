// The desktop app's window layout: the tree, the operations on it and the file's parser. No DOM and no Tauri.
import assert from 'node:assert/strict';
import test from 'node:test';

const {
  browserPane,
  open,
  openBrowser,
  split,
  closePane,
  movePane,
  resize,
  focusPane,
  neighbour,
  toggleZoom,
  newTab,
  closeTab,
  showTab,
  moveTab,
  openTree,
  rects,
  borders,
  onScreen,
  toConnect,
  parseLayout,
} = await import(new URL('../../../desktop/app/ui/layout/layout-model.js', import.meta.url).href);

const session = (uid, gateway = 'g1', title = uid) => ({gateway, uid, title});
const keyOf = ({gateway, uid}) => `${gateway}/${uid}`;
const fresh = () => parseLayout(null);
const paneOf = (tab) => tab.root;
const NOT_FOUND = Symbol('not found');
const sessionAt = (layout, paneId) => {
  const walk = (node) => {
    if (node.kind === 'pane') return node.id === paneId ? node.session : NOT_FOUND;
    const first = walk(node.first);
    return first !== NOT_FOUND ? first : walk(node.second);
  };
  for (const tab of layout.tabs) {
    const found = walk(tab.root);
    if (found !== NOT_FOUND) return found;
  }
  return NOT_FOUND;
};
const containsSession = (layout, id) =>
  layout.tabs.some((tab) => walkPanes(tab.root).some((pane) => pane.session && keyOf(pane.session) === keyOf(id)));
const walkPanes = (node, out = []) => {
  if (node.kind === 'pane') out.push(node);
  else {
    walkPanes(node.first, out);
    walkPanes(node.second, out);
  }
  return out;
};
const walkSplits = (node, out = []) => {
  if (node.kind === 'split') {
    out.push(node);
    walkSplits(node.first, out);
    walkSplits(node.second, out);
  }
  return out;
};
const idsOf = (layout) => {
  const ids = [];
  for (const tab of layout.tabs) {
    ids.push(tab.id);
    const walk = (node) => {
      ids.push(node.id);
      if (node.kind === 'split') {
        walk(node.first);
        walk(node.second);
      }
    };
    walk(tab.root);
  }
  return ids;
};
const closeTo = (a, b) => Math.abs(a - b) < 1e-9;
const deepFreeze = (value) => {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.freeze(value);
    for (const child of Object.values(value)) deepFreeze(child);
  }
  return value;
};

test('open fills the focused pane, replaces what is there and reuses an open session', () => {
  const start = fresh();
  const paneId = paneOf(start.tabs[0]).id;
  const a = open(start, session('a'));
  assert.notEqual(a, start);
  assert.equal(sessionAt(a, paneId).uid, 'a');
  assert.equal(start.tabs[0].root.session, null);
  const b = open(a, session('b'));
  assert.equal(sessionAt(b, paneId).uid, 'b');
  assert.equal(containsSession(b, session('a')), false);

  const right = split(b, paneId, 'right', session('c'));
  const newPane = walkPanes(right.tabs[0].root).find((pane) => pane.id !== paneId).id;
  const other = focusPane(right, paneId);
  const back = open(other, session('c'));
  assert.equal(back.tabs[0].focus, newPane);
  assert.equal(back.current, back.tabs[0].id);
  assert.equal(back.tabs.length, 1);
});

test('open shows the tab of a session that is in another tab', () => {
  const start = fresh();
  const first = paneOf(start.tabs[0]).id;
  const withA = open(start, session('a'));
  const second = newTab(withA, session('b'));
  assert.equal(second.tabs.length, 2);
  const back = open(second, session('a'));
  assert.equal(back.current, back.tabs[0].id);
  assert.equal(back.tabs[0].focus, first);
});

test('split puts the new pane on the asked side, half the size, with the focus', () => {
  const base = open(fresh(), session('a'));
  const id = paneOf(base.tabs[0]).id;

  const right = split(base, id, 'right', session('b'));
  let root = right.tabs[0].root;
  assert.equal(root.kind, 'split');
  assert.equal(root.axis, 'row');
  assert.equal(root.ratio, 0.5);
  assert.equal(root.first.id, id);
  assert.equal(root.second.session.uid, 'b');
  assert.equal(right.tabs[0].focus, root.second.id);
  assert.equal(base.tabs[0].root.kind, 'pane');

  const left = split(base, id, 'left', session('b')).tabs[0].root;
  assert.equal(left.first.session.uid, 'b');
  assert.equal(left.second.id, id);

  const top = split(base, id, 'top', session('b')).tabs[0].root;
  assert.equal(top.axis, 'column');
  assert.equal(top.first.session.uid, 'b');
  assert.equal(top.second.id, id);

  const bottom = split(base, id, 'bottom', session('b')).tabs[0].root;
  assert.equal(bottom.axis, 'column');
  assert.equal(bottom.first.id, id);
  assert.equal(bottom.second.session.uid, 'b');
});

test('a split moves a session that is open elsewhere and closes its old pane', () => {
  const base = open(fresh(), session('a'));
  const a = base.tabs[0].focus;
  let layout = split(base, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session?.uid === 'b').id;
  layout = split(layout, b, 'right', session('c'));
  const c = walkPanes(layout.tabs[0].root).find((pane) => pane.session?.uid === 'c').id;
  layout = toggleZoom(layout, a);
  const moved = split(layout, c, 'bottom', session('a'));
  const panes = walkPanes(moved.tabs[0].root);
  assert.equal(panes.length, 3);
  assert.equal(
    panes.some((pane) => pane.id === a),
    false,
  );
  assert.equal(panes.filter((pane) => pane.session?.uid === 'a').length, 1);
  assert.equal(
    panes.some((pane) => pane.session === null),
    false,
  );
  assert.equal(moved.tabs[0].zoomed, null);

  const same = split(layout, c, 'right', session('c'));
  assert.equal(same, layout);
});

test('a split with a session from another tab closes that tab when it was its only pane', () => {
  let layout = open(fresh(), session('a'));
  layout = newTab(layout, session('b'));
  const b = layout.tabs[1].focus;
  const moved = split(layout, b, 'right', session('a'));
  assert.equal(moved.tabs.length, 1);
  assert.equal(moved.tabs[0].id, layout.tabs[1].id);
  assert.equal(moved.tabs[0].root.first.id, b);
  assert.equal(sessionAt(moved, moved.tabs[0].root.second.id).uid, 'a');
});

test('a split refuses a 17th pane in a tab', () => {
  let layout = open(fresh(), session('0'));
  for (let i = 1; i < 16; i++) {
    const focus = layout.tabs[0].focus;
    layout = split(layout, focus, 'right', session(String(i)));
  }
  assert.equal(walkPanes(layout.tabs[0].root).length, 16);
  const refused = split(layout, layout.tabs[0].focus, 'right', session('17'));
  assert.equal(refused, layout);
});

test('closePane gives the space to the neighbour and the focus, and collapses three levels', () => {
  let layout = open(fresh(), session('a'));
  const a = paneOf(layout.tabs[0]).id;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  layout = split(layout, b, 'bottom', session('c'));
  const c = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'c').id;
  layout = split(layout, a, 'bottom', session('d'));
  const d = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'd').id;

  const withoutC = closePane(focusPane(layout, c), c);
  assert.equal(withoutC.tabs[0].focus, b);
  assert.equal(walkPanes(withoutC.tabs[0].root).length, 3);
  assert.equal(walkSplits(withoutC.tabs[0].root).length, 2);

  const withoutB = closePane(withoutC, b);
  assert.equal(walkPanes(withoutB.tabs[0].root).length, 2);
  assert.equal(walkSplits(withoutB.tabs[0].root).length, 1);

  const withoutA = closePane(withoutB, a);
  const remaining = walkPanes(withoutA.tabs[0].root);
  assert.equal(remaining.length, 1);
  assert.equal(remaining[0].id, d);
  assert.equal(withoutA.tabs[0].focus, d);
  assert.equal(withoutA.tabs[0].root.kind, 'pane');
});

test('closing the last pane of a tab closes the tab, next else before; the last tab becomes empty', () => {
  const base = open(fresh(), session('a'));
  const a = base.tabs[0].focus;
  let layout = newTab(base, session('b'));
  const tabB = layout.tabs[1];
  const b = tabB.focus;
  layout = newTab(layout, session('c'));
  const tabC = layout.tabs[2];
  assert.equal(layout.current, tabC.id);

  const closedC = closePane(layout, tabC.focus);
  assert.equal(closedC.tabs.length, 2);
  assert.equal(closedC.current, tabB.id);
  assert.equal(closedC.tabs[1].id, tabB.id);

  const closedA = closePane(closedC, a);
  assert.equal(closedA.tabs.length, 1);
  assert.equal(closedA.tabs[0].id, tabB.id);
  assert.equal(closedA.current, tabB.id);

  const last = closePane(closedA, b);
  assert.equal(last.tabs.length, 1);
  assert.equal(walkPanes(last.tabs[0].root).length, 1);
  assert.equal(walkPanes(last.tabs[0].root)[0].session, null);
  assert.notEqual(walkPanes(last.tabs[0].root)[0].id, b);
  assert.equal(last.tabs[0].focus, walkPanes(last.tabs[0].root)[0].id);
  assert.equal(last.tabs[0].zoomed, null);
});

test('closePane ends the zoom of a tab whose tree changed', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  const zoomed = toggleZoom(layout, a);
  const closed = closePane(zoomed, b);
  assert.equal(closed.tabs[0].zoomed, null);
});

test('movePane splits the target with the moved pane, also over tabs, and center swaps', () => {
  const start = open(fresh(), session('a'));
  const a = start.tabs[0].focus;
  let layout = split(start, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  layout = split(layout, b, 'right', session('c'));
  const c = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'c').id;

  const moved = movePane(layout, a, c, 'left');
  let root = moved.tabs[0].root;
  assert.equal(walkPanes(root).length, 3);
  const cNode = walkSplits(root).find(
    (node) =>
      walkPanes(node.first).some((pane) => pane.id === a) && walkPanes(node.second).some((pane) => pane.id === c),
  );
  assert.ok(cNode);
  assert.equal(cNode.axis, 'row');
  assert.equal(cNode.first.id, a);
  assert.equal(moved.tabs[0].focus, a);

  const swapped = movePane(layout, a, c, 'center');
  const aRect = rects(swapped.tabs[0]).find((r) => r.id === a);
  const cRect = rects(swapped.tabs[0]).find((r) => r.id === c);
  const oldA = rects(layout.tabs[0]).find((r) => r.id === a);
  const oldC = rects(layout.tabs[0]).find((r) => r.id === c);
  assert.equal(aRect.x, oldC.x);
  assert.equal(cRect.x, oldA.x);

  const withOtherTab = newTab(layout, session('d'));
  const d = withOtherTab.tabs[1].focus;
  const over = movePane(withOtherTab, a, d, 'bottom');
  assert.equal(over.current, over.tabs[1].id);
  assert.equal(containsSession({...over, tabs: [over.tabs[0]]}, session('a')), false);
  assert.equal(walkPanes(over.tabs[1].root).filter((pane) => pane.session?.uid === 'a').length, 1);

  const only = open(fresh(), session('x'));
  const x = only.tabs[0].focus;
  const two = newTab(only, session('y'));
  const y = two.tabs[1].focus;
  const movedTab = movePane(two, x, y, 'right');
  assert.equal(movedTab.tabs.length, 1);
  assert.equal(movedTab.tabs[0].id, two.tabs[1].id);
});

test('movePane swaps across tabs and refuses to overfill a tab', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = newTab(layout, session('b'));
  const b = layout.tabs[1].focus;
  const swapped = movePane(layout, a, b, 'center');
  assert.equal(swapped.tabs.length, 2);
  assert.equal(walkPanes(swapped.tabs[0].root)[0].id, b);
  assert.equal(walkPanes(swapped.tabs[1].root)[0].id, a);
  assert.equal(sessionAt(swapped, a).uid, 'a');
  assert.equal(sessionAt(swapped, b).uid, 'b');
  assert.equal(swapped.tabs[0].focus, b);
  assert.equal(swapped.tabs[1].focus, a);
  assert.equal(swapped.current, swapped.tabs[1].id);

  let full = open(fresh(), session('0'));
  for (let i = 1; i < 16; i++) full = split(full, full.tabs[0].focus, 'right', session(String(i)));
  const withTwo = newTab(full, session('other'));
  const other = withTwo.tabs[1].focus;
  const source = withTwo.tabs[0].focus;
  assert.equal(movePane(withTwo, other, source, 'right'), withTwo);
});

test('movePane ends the zoom of the tabs whose tree changed', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  layout = toggleZoom(layout, a);
  assert.equal(movePane(layout, b, a, 'center').tabs[0].zoomed, null);
  assert.equal(movePane(layout, a, a, 'left'), layout);
});

test('resize clamps the ratio and keeps the zoom', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const splitId = layout.tabs[0].root.id;
  const zoomed = toggleZoom(layout, a);
  const resized = resize(zoomed, splitId, 0.25);
  assert.equal(resized.tabs[0].root.ratio, 0.25);
  assert.equal(resized.tabs[0].zoomed, a);
  assert.equal(resize(zoomed, splitId, 0.01).tabs[0].root.ratio, 0.1);
  assert.equal(resize(zoomed, splitId, 5).tabs[0].root.ratio, 0.9);
  assert.equal(resize(zoomed, 'missing', 0.2), zoomed);
});

test('focusPane shows the tab and clears a zoom on another pane', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  const zoomed = toggleZoom(layout, a);
  assert.equal(focusPane(zoomed, a), zoomed);
  const focused = focusPane(zoomed, b);
  assert.equal(focused.tabs[0].focus, b);
  assert.equal(focused.tabs[0].zoomed, null);
  assert.equal(focusPane(layout, 'missing'), layout);
});

test('neighbour finds the pane that shares the longest edge, first on a tie', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  layout = split(layout, a, 'bottom', session('c'));
  const c = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'c').id;

  // Left column: a on top, c below; right column: b.
  assert.equal(neighbour(layout, b, 'left'), a);
  assert.equal(neighbour(layout, c, 'right'), b);
  assert.equal(neighbour(layout, a, 'down'), c);
  assert.equal(neighbour(layout, c, 'up'), a);
  assert.equal(neighbour(layout, a, 'left'), null);

  const leftColumn = walkSplits(layout.tabs[0].root).find((node) => node.axis === 'column');
  const taller = resize(layout, leftColumn.id, 0.3);
  // Now c shares 0.7 of b's left edge, a shares 0.3: c is the right neighbour's left.
  assert.equal(neighbour(taller, b, 'left'), c);

  assert.equal(neighbour(toggleZoom(layout, b), b, 'left'), null);
  assert.equal(neighbour(layout, 'missing', 'left'), null);
});

test('neighbour compares edges with tolerance at three levels of splits', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session?.uid === 'b').id;
  layout = split(layout, b, 'bottom', session('c'));
  const c = walkPanes(layout.tabs[0].root).find((pane) => pane.session?.uid === 'c').id;
  layout = split(layout, c, 'left', session('d'));
  const d = walkPanes(layout.tabs[0].root).find((pane) => pane.session?.uid === 'd').id;
  const root = layout.tabs[0].root;
  const column = root.second;
  layout = resize(layout, root.id, 0.1);
  layout = resize(layout, column.id, 0.3);
  layout = resize(layout, column.second.id, 0.3);

  assert.equal(neighbour(layout, a, 'right'), d);
  assert.equal(neighbour(layout, b, 'down'), c);
  assert.equal(neighbour(layout, d, 'right'), c);
  assert.equal(neighbour(layout, d, 'up'), b);
  assert.equal(neighbour(layout, c, 'up'), b);
});

test('toggleZoom shows a pane alone and onScreen and rects follow it', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  const zoomed = toggleZoom(layout, b);
  assert.equal(zoomed.tabs[0].zoomed, b);
  assert.equal(zoomed.tabs[0].focus, b);
  assert.deepEqual(onScreen(zoomed), [b]);
  assert.deepEqual(rects(zoomed.tabs[0]), [{id: b, x: 0, y: 0, width: 1, height: 1}]);
  assert.deepEqual(borders(zoomed.tabs[0]), []);

  const other = toggleZoom(zoomed, a);
  assert.equal(other.tabs[0].zoomed, a);
  const back = toggleZoom(other, a);
  assert.equal(back.tabs[0].zoomed, null);
  assert.deepEqual(onScreen(back).sort(), [a, b].sort());
});

test('newTab with a session that is open elsewhere closes its old pane', () => {
  let layout = open(fresh(), session('a'));
  const aTab = layout.tabs[0].id;
  layout = newTab(layout, session('b'));
  const moved = newTab(layout, session('a'));
  assert.equal(moved.tabs.length, 2);
  assert.equal(
    moved.tabs.some((tab) => tab.id === aTab),
    false,
  );
  assert.equal(moved.current, moved.tabs[1].id);
  assert.equal(walkPanes(moved.tabs[1].root)[0].session.uid, 'a');
  assert.equal(sessionAt(moved, moved.tabs[0].focus).uid, 'b');

  const single = newTab(open(fresh(), session('a')), session('a'));
  assert.equal(single.tabs.length, 2);
  assert.equal(single.tabs[0].root.session, null);
  assert.equal(single.tabs[1].root.session.uid, 'a');
});

test('tabs: newTab, closeTab, showTab and moveTab', () => {
  const base = open(fresh(), session('a'));
  const first = base.tabs[0].id;
  const one = newTab(base);
  assert.equal(one.tabs.length, 2);
  assert.equal(one.current, one.tabs[1].id);
  assert.equal(walkPanes(one.tabs[1].root)[0].session, null);
  assert.equal(closeTab(base, first), base);

  const two = newTab(one, session('b'));
  const ids = two.tabs.map((tab) => tab.id);
  assert.equal(two.current, ids[2]);

  const moved = moveTab(two, ids[2], 0);
  assert.deepEqual(
    moved.tabs.map((tab) => tab.id),
    [ids[2], ids[0], ids[1]],
  );
  assert.equal(moved.current, ids[2]);
  assert.equal(moveTab(two, ids[0], 0), two);
  assert.equal(moveTab(two, 'missing', 0), two);

  const shown = showTab(moved, ids[0]);
  assert.equal(shown.current, ids[0]);
  assert.equal(showTab(shown, ids[0]), shown);
  assert.equal(showTab(shown, 'missing'), shown);

  const closedFirst = closeTab(shown, ids[0]);
  assert.equal(closedFirst.tabs.length, 2);
  assert.equal(closedFirst.current, ids[1]);

  const closedCurrent = closeTab(moved, ids[2]);
  assert.equal(closedCurrent.current, ids[0]);

  const closedMiddle = closeTab(moveTab(shown, ids[1], 1), ids[0]);
  assert.equal(closedMiddle.tabs.length, 2);
});

test('rects and borders describe splits in shares, with areas adding to 1', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const root = layout.tabs[0].root;
  const b = root.second.id;
  layout = split(layout, b, 'bottom', session('c'));
  const splitB = layout.tabs[0].root.second.id;
  layout = resize(layout, splitB, 0.3);

  const boxes = rects(layout.tabs[0]);
  assert.equal(boxes.length, 3);
  const area = boxes.reduce((sum, box) => sum + box.width * box.height, 0);
  assert.ok(closeTo(area, 1));
  const boxA = boxes.find((box) => box.id === a);
  assert.deepEqual(boxA, {id: a, x: 0, y: 0, width: 0.5, height: 1});
  const boxB = boxes.find((box) => box.id === b);
  assert.ok(closeTo(boxB.x, 0.5) && closeTo(boxB.width, 0.5) && closeTo(boxB.height, 0.3));

  const lines = borders(layout.tabs[0]);
  assert.equal(lines.length, 2);
  const outer = lines.find((line) => line.id === root.id);
  assert.deepEqual(outer, {id: root.id, axis: 'row', x: 0.5, y: 0, length: 1, from: 0, span: 1});
  const inner = lines.find((line) => line.id === splitB);
  assert.ok(closeTo(inner.x, 0.5) && closeTo(inner.y, 0.3) && closeTo(inner.length, 0.5));
  assert.equal(inner.axis, 'column');
  assert.ok(closeTo(inner.from, 0) && closeTo(inner.span, 1));
});

test('onScreen and toConnect put the visible sessions first, then by tab order up to the limit', () => {
  let layout = open(fresh(), session('a'));
  const a = layout.tabs[0].focus;
  layout = split(layout, a, 'right', session('b'));
  const b = walkPanes(layout.tabs[0].root).find((pane) => pane.session.uid === 'b').id;
  layout = split(layout, b, 'right');
  const empty = walkPanes(layout.tabs[0].root).find((pane) => pane.session === null).id;
  layout = newTab(layout, session('c'));
  const c = layout.tabs[1].focus;
  layout = split(layout, c, 'right', session('d'));

  const shown = onScreen(layout);
  assert.deepEqual(shown, [c, walkPanes(layout.tabs[1].root).find((pane) => pane.session?.uid === 'd').id]);
  assert.equal(shown.includes(empty), false);
  assert.deepEqual(toConnect(layout, 10).map(keyOf), [
    keyOf(session('c')),
    keyOf(session('d')),
    keyOf(session('a')),
    keyOf(session('b')),
  ]);
  assert.deepEqual(toConnect(toggleZoom(layout, a), 10).map(keyOf), [
    keyOf(session('a')),
    keyOf(session('b')),
    keyOf(session('c')),
    keyOf(session('d')),
  ]);
  assert.deepEqual(toConnect(layout, 2).map(keyOf), [keyOf(session('c')), keyOf(session('d'))]);
  assert.deepEqual(toConnect(layout, 0), []);
});

test('openTree puts the PM on the left and the first 15 children in an equal column', () => {
  const base = open(fresh(), session('existing'));
  const children = Array.from({length: 17}, (_, i) => session(`c${i}`));
  const layout = openTree(base, session('pm'), children);
  assert.equal(layout.tabs.length, 2);
  const tab = layout.tabs[1];
  assert.equal(layout.current, tab.id);
  assert.equal(tab.zoomed, null);
  const panes = walkPanes(tab.root);
  assert.equal(panes.length, 16);
  assert.equal(
    panes.some((pane) => pane.session?.uid === 'c15'),
    false,
  );
  const boxes = rects(tab);
  const pm = boxes.find((box) => walkPanes(tab.root).find((pane) => pane.id === box.id).session.uid === 'pm');
  assert.deepEqual(pm, {id: pm.id, x: 0, y: 0, width: 0.5, height: 1});
  const childBoxes = boxes.filter((box) => box.id !== pm.id);
  assert.equal(childBoxes.length, 15);
  for (const box of childBoxes) {
    assert.ok(closeTo(box.width, 0.5));
    assert.ok(closeTo(box.height, 1 / 15));
  }
  for (const box of childBoxes) {
    assert.ok(box.y >= -1e-9 && box.y + box.height <= 1 + 1e-9);
  }
  assert.equal(tab.focus, pm.id);

  const single = openTree(fresh(), session('p'), [session('only')]);
  assert.equal(walkPanes(single.tabs[1].root).length, 2);
  const noKids = openTree(fresh(), session('p'), []);
  assert.equal(walkPanes(noKids.tabs[1].root).length, 1);
  assert.equal(walkPanes(noKids.tabs[1].root)[0].session.uid, 'p');
});

test('openTree closes old panes of listed sessions and makes duplicates empty', () => {
  let base = open(fresh(), session('pm'));
  base = split(base, base.tabs[0].focus, 'right', session('a'));
  const layout = openTree(base, session('pm'), [session('pm'), session('a'), session('a')]);
  assert.equal(layout.tabs[0].root.kind, 'pane');
  assert.equal(layout.tabs[0].root.session, null);
  assert.equal(walkPanes(layout.tabs[0].root).length, 1);
  const panes = walkPanes(layout.tabs[1].root);
  assert.equal(panes.filter((pane) => pane.session?.uid === 'pm').length, 1);
  assert.equal(panes.filter((pane) => pane.session?.uid === 'a').length, 1);
  assert.equal(panes.filter((pane) => pane.session === null).length, 2);
});

test('parseLayout returns a new empty layout for garbage and newer versions', () => {
  for (const value of [null, 3, 'x', [], {}, {version: 2, tabs: []}, {version: 0, tabs: []}]) {
    const layout = parseLayout(value);
    assert.equal(layout.version, 1);
    assert.equal(layout.tabs.length, 1);
    assert.equal(walkPanes(layout.tabs[0].root).length, 1);
    assert.equal(walkPanes(layout.tabs[0].root)[0].session, null);
    assert.equal(layout.current, layout.tabs[0].id);
    assert.equal(layout.tabs[0].focus, walkPanes(layout.tabs[0].root)[0].id);
  }
});

test('parseLayout repairs ratios, focus, zoom, current and duplicate sessions', () => {
  const layout = {
    version: 1,
    current: 'gone',
    tabs: [
      {
        id: 't1',
        focus: 'gone',
        zoomed: 'gone',
        root: {
          kind: 'split',
          id: 's1',
          axis: 'row',
          ratio: 9,
          first: {kind: 'pane', id: 'p1', session: session('a')},
          second: {
            kind: 'split',
            id: 's2',
            axis: 'column',
            ratio: -2,
            first: {kind: 'pane', id: 'p2', session: session('a')},
            second: {kind: 'pane', id: 'p3', session: {gateway: 'g1', uid: 7}},
          },
        },
      },
      {
        id: 't2',
        focus: 'p4',
        zoomed: 's3',
        root: {
          kind: 'split',
          id: 's3',
          axis: 'row',
          ratio: 0.4,
          first: {kind: 'pane', id: 'p4', session: session('b', 'g2')},
          second: {kind: 'pane', id: 'p5', session: session('a', 'g2')},
        },
      },
    ],
  };
  const before = JSON.stringify(layout);
  const parsed = parseLayout(layout);
  assert.equal(JSON.stringify(layout), before);
  assert.equal(parsed.tabs.length, 2);
  assert.equal(parsed.current, 't1');
  assert.equal(parsed.tabs[0].focus, 'p1');
  assert.equal(parsed.tabs[0].zoomed, null);
  assert.equal(parsed.tabs[0].root.ratio, 0.9);
  assert.equal(parsed.tabs[0].root.second.ratio, 0.1);
  assert.equal(sessionAt(parsed, 'p1').uid, 'a');
  assert.equal(sessionAt(parsed, 'p2'), null);
  assert.equal(sessionAt(parsed, 'p3'), null);
  assert.equal(parsed.tabs[1].zoomed, null);
  const withSplit = {...layout.tabs[1], zoomed: 's3'};
  assert.equal(parseLayout({version: 1, current: 't2', tabs: [layout.tabs[0], withSplit]}).tabs[1].zoomed, null);
});

test('parseLayout keeps a zoomed pane and drops tabs it cannot read', () => {
  const valid = open(fresh(), session('a'));
  const validTab = valid.tabs[0];
  const withZoom = {...validTab, zoomed: validTab.focus};
  const parsed = parseLayout({version: 1, current: 'gone', tabs: [withZoom]});
  assert.equal(parsed.tabs[0].zoomed, validTab.focus);
  assert.equal(parsed.current, withZoom.id);

  const tooMany = {
    id: 'many',
    focus: 'p0',
    zoomed: null,
    root: Array.from({length: 16}, (_, i) => i).reduce(
      (root, i) => ({
        kind: 'split',
        id: `s${i}`,
        axis: 'row',
        ratio: 0.5,
        first: root,
        second: {kind: 'pane', id: `p${i + 1}`, session: null},
      }),
      {kind: 'pane', id: 'p0', session: null},
    ),
  };
  const cases = [
    {id: 'bad-kind', root: {kind: 'what', id: 'x'}},
    {id: 'empty-split', root: {kind: 'split', id: 's', axis: 'row', ratio: 0.5, first: null, second: null}},
    {
      id: 'dup',
      focus: 'p1',
      root: {
        kind: 'split',
        id: 's',
        axis: 'row',
        ratio: 0.5,
        first: {kind: 'pane', id: 'p1', session: null},
        second: {kind: 'pane', id: 'p1', session: null},
      },
    },
    tooMany,
  ];
  for (const bad of cases) {
    const kept = parseLayout({version: 1, current: 'bad-kind', tabs: [bad, validTab]});
    assert.equal(kept.tabs.length, 1, `drops ${bad.id}`);
    assert.equal(kept.tabs[0].id, validTab.id);
    assert.equal(kept.current, validTab.id);
    const none = parseLayout({version: 1, tabs: [bad]});
    assert.equal(none.tabs.length, 1);
    assert.equal(walkPanes(none.tabs[0].root)[0].session, null);
  }
});

test('operations never change their argument and the same layout after a round trip', () => {
  const start = fresh();
  const frozen = deepFreeze(start);
  const opened = open(frozen, session('a'));
  const withTwo = split(opened, opened.tabs[0].focus, 'right', session('b'));
  const copy = JSON.parse(JSON.stringify(withTwo));
  assert.deepEqual(parseLayout(copy), withTwo);
  assert.notEqual(parseLayout(copy), withTwo);
});

// A tiny seeded generator, so a failure can be repeated: mulberry32.
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function checkLayout(layout, step) {
  assert.equal(layout.version, 1, `step ${step}: version`);
  assert.ok(layout.tabs.length >= 1, `step ${step}: at least one tab`);
  const allIds = idsOf(layout);
  assert.equal(new Set(allIds).size, allIds.length, `step ${step}: ids unique`);
  const tabIds = new Set(layout.tabs.map((tab) => tab.id));
  assert.ok(tabIds.has(layout.current), `step ${step}: current exists`);
  const open = new Set();
  for (const tab of layout.tabs) {
    const panes = walkPanes(tab.root);
    assert.ok(panes.length >= 1 && panes.length <= 16, `step ${step}: pane count ${panes.length}`);
    const paneIds = new Set(panes.map((pane) => pane.id));
    assert.ok(paneIds.has(tab.focus), `step ${step}: focus exists`);
    assert.ok(tab.zoomed === null || paneIds.has(tab.zoomed), `step ${step}: zoom exists`);
    for (const pane of panes) {
      if (!pane.session) continue;
      const key = keyOf(pane.session);
      assert.equal(open.has(key), false, `step ${step}: session ${key} twice`);
      open.add(key);
    }
    for (const node of walkSplits(tab.root)) {
      assert.ok(node.axis === 'row' || node.axis === 'column', `step ${step}: axis`);
      assert.ok(
        Number.isFinite(node.ratio) && node.ratio >= 0.1 && node.ratio <= 0.9,
        `step ${step}: ratio ${node.ratio}`,
      );
    }
    const boxes = rects(tab);
    assert.equal(boxes.length, tab.zoomed === null ? panes.length : 1, `step ${step}: rect count`);
    const area = boxes.reduce((sum, box) => sum + box.width * box.height, 0);
    assert.ok(closeTo(area, 1), `step ${step}: area ${area}`);
    for (const box of boxes) {
      assert.ok(box.width > 0 && box.height > 0, `step ${step}: positive box`);
    }
  }
  const copy = JSON.parse(JSON.stringify(layout));
  assert.deepEqual(parseLayout(copy), layout, `step ${step}: round trip`);
}

test('2000 random operations keep every rule, and parseLayout round-trips each', () => {
  const rng = mulberry32(865);
  const pick = (items) => items[Math.floor(rng() * items.length)];
  const chance = (p) => rng() < p;
  const sides = ['left', 'right', 'top', 'bottom'];
  const directions = ['left', 'right', 'up', 'down'];
  const sessionPool = Array.from({length: 24}, (_, i) => session(`u${i}`, `g${1 + (i % 2)}`));
  const randomSession = () => pick(sessionPool);

  let layout = deepFreeze(fresh());
  for (let step = 0; step < 2000; step++) {
    const tabs = layout.tabs;
    const tab = pick(tabs);
    const panes = walkPanes(tab.root);
    const paneId = pick(panes).id;
    const splitIds = tabs.flatMap((t) => walkSplits(t.root).map((node) => node.id));

    const roll = rng();
    let next = layout;
    if (roll < 0.16) next = open(layout, randomSession());
    else if (roll < 0.32) next = split(layout, paneId, pick(sides), chance(0.8) ? randomSession() : null);
    else if (roll < 0.46) next = closePane(layout, paneId);
    else if (roll < 0.6) {
      const target = pick(tabs.flatMap((each) => walkPanes(each.root))).id;
      next = movePane(layout, paneId, target, pick([...sides, 'center']));
    } else if (roll < 0.68 && splitIds.length) next = resize(layout, pick(splitIds), rng() * 1.4 - 0.2);
    else if (roll < 0.76) next = focusPane(layout, paneId);
    else if (roll < 0.82) {
      const found = neighbour(layout, paneId, pick(directions));
      if (found) {
        assert.ok(
          panes.some((pane) => pane.id === found),
          `step ${step}: neighbour in tab`,
        );
        next = focusPane(layout, found);
      }
    } else if (roll < 0.88) next = toggleZoom(layout, paneId);
    else if (roll < 0.92) next = newTab(layout, chance(0.5) ? randomSession() : null);
    else if (roll < 0.95) next = closeTab(layout, pick(tabs).id);
    else if (roll < 0.97) next = showTab(layout, pick(tabs).id);
    else if (roll < 0.99) next = moveTab(layout, pick(tabs).id, Math.floor(rng() * (tabs.length + 2)) - 1);
    else {
      const count = Math.floor(rng() * 18);
      const children = Array.from({length: count}, () => randomSession());
      next = openTree(layout, chance(0.8) ? randomSession() : null, children);
    }

    checkLayout(next, step);
    if (next !== layout) layout = deepFreeze(next);
  }
});

test('the layout core calls the two Rust commands', async () => {
  const calls = [];
  globalThis.window = {
    __TAURI__: {
      core: {
        invoke: async (command, args) => {
          calls.push([command, args]);
          return {layout: null, problem: null};
        },
      },
    },
  };
  try {
    const {core} = await import(new URL('../../../desktop/app/ui/layout/core.js', import.meta.url).href);
    const loaded = await core.load();
    assert.deepEqual(loaded, {layout: null, problem: null});
    const layout = fresh();
    await core.save(layout);
    assert.deepEqual(calls, [
      ['layout', undefined],
      ['layout_save', {layout}],
    ]);
  } finally {
    delete globalThis.window;
  }
});

const browserOf = (layout, gateway = 'g1') => browserPane(layout, gateway)?.pane;
const focusOf = (layout) => layout.tabs.find((tab) => tab.id === layout.current).focus;

test('a browser fills the empty pane, or opens beside the focused session', () => {
  const alone = openBrowser(fresh(), 'g1');
  assert.deepEqual(paneOf(alone.tabs[0]).browser, {gateway: 'g1'});
  assert.equal(paneOf(alone.tabs[0]).session, null);

  const beside = openBrowser(open(fresh(), session('a')), 'g1');
  const panes = walkPanes(beside.tabs[0].root);
  assert.deepEqual(
    panes.map((pane) => pane.session?.uid ?? pane.browser.gateway),
    ['a', 'g1'],
  );
  assert.equal(focusOf(beside), panes[1].id);
});

test('a gateway has one browser pane, and opening it again goes there', () => {
  const first = openBrowser(fresh(), 'g1');
  const pane = browserOf(first);
  const elsewhere = newTab(first, session('a'));
  const back = openBrowser(elsewhere, 'g1');
  assert.equal(back.current, first.tabs[0].id);
  assert.equal(browserOf(back), pane);
  const both = openBrowser(back, 'g2');
  assert.notEqual(browserOf(both, 'g2').id, pane.id);
  assert.equal(openBrowser(both, ''), both);
});

test('a browser that finds no room in the tab gets a tab of its own', () => {
  let layout = open(fresh(), session('s0'));
  for (let at = 1; at < 16; at += 1) layout = split(layout, focusOf(layout), 'right', session(`s${at}`));
  const next = openBrowser(layout, 'g1');
  assert.equal(next.tabs.length, 2);
  assert.equal(focusOf(next), browserOf(next).id);
});

test('a session never takes the place of a browser', () => {
  const layout = openBrowser(fresh(), 'g1');
  const pane = browserOf(layout);
  const next = open(layout, session('a'));
  assert.equal(browserOf(next), pane);
  assert.ok(containsSession(next, session('a')));
  assert.equal(next.tabs.length, 1);
});

test('a session finds room also when a full tab has the focus on its browser', () => {
  let layout = openBrowser(fresh(), 'g1');
  for (let at = 1; at < 16; at += 1) layout = split(layout, browserOf(layout).id, 'right', session(`s${at}`));
  const next = open(focusPane(layout, browserOf(layout).id), session('a'));
  assert.ok(browserOf(next));
  assert.equal(next.tabs.length, 2);
  assert.ok(containsSession(next, session('a')));
});

test('the file keeps browsers, one for each gateway', () => {
  const pane = (id, browser) => ({kind: 'pane', id, session: null, browser});
  const splitOf = (id, first, second) => ({kind: 'split', id, axis: 'row', ratio: 0.5, first, second});
  const root = splitOf(
    's',
    pane('p1', {gateway: 'g1', other: 1}),
    splitOf('t', pane('p2', {gateway: 'g1'}), pane('p3', {})),
  );
  const parsed = parseLayout({version: 1, current: 't1', tabs: [{id: 't1', root, focus: 'p1', zoomed: null}]});
  assert.deepEqual(walkPanes(parsed.tabs[0].root), [
    {kind: 'pane', id: 'p1', session: null, browser: {gateway: 'g1'}},
    {kind: 'pane', id: 'p2', session: null},
    {kind: 'pane', id: 'p3', session: null},
  ]);
  assert.deepEqual(parseLayout(JSON.parse(JSON.stringify(parsed))), parsed);
});
