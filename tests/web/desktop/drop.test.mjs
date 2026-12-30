import assert from 'node:assert/strict';
import test from 'node:test';
import '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/layout/${name}`, import.meta.url).href);
const {applyDrop, areaOf, zoneOf} = await load('drop-model.js');
const {browserPane, newTab, open, openBrowser, parseLayout, split} = await load('layout-model.js');
const {panesOf} = await load('layout-tree.js');

const session = (uid) => ({gateway: 'g', uid, title: uid});
const uids = (tab) => panesOf(tab.root).map((pane) => pane.session?.uid ?? '-');
const ids = (tab) => panesOf(tab.root).map((pane) => pane.id);

/** A | B in one tab. */
function two() {
  const one = open(parseLayout(null), session('a'));
  return split(one, ids(one.tabs[0])[0], 'right', session('b'));
}
const row = (uid) => ({kind: 'session', session: session(uid)});
const pane = (paneId) => ({kind: 'pane', paneId});
const onto = (paneId, zone) => ({kind: 'pane', paneId, zone});

test('the outer quarter of a pane is a side, and the rest is its middle', () => {
  const box = {left: 100, top: 100, width: 400, height: 200};
  assert.equal(zoneOf(box, 110, 200), 'left');
  assert.equal(zoneOf(box, 490, 200), 'right');
  assert.equal(zoneOf(box, 300, 110), 'top');
  assert.equal(zoneOf(box, 300, 290), 'bottom');
  assert.equal(zoneOf(box, 300, 200), 'center');
  assert.equal(zoneOf(box, 120, 104), 'top'); // the nearer edge, by share
  assert.deepEqual(areaOf(box, 'right'), {left: 300, top: 100, width: 200, height: 200});
  assert.deepEqual(areaOf(box, 'top'), {left: 100, top: 100, width: 400, height: 100});
  assert.deepEqual(areaOf(box, 'center'), box);
});

test('a session dropped on a side splits it, and on the middle takes its place', () => {
  const layout = two();
  const [a] = ids(layout.tabs[0]);
  assert.deepEqual(uids(applyDrop(layout, row('c'), onto(a, 'left')).tabs[0]), ['c', 'a', 'b']);
  assert.deepEqual(uids(applyDrop(layout, row('c'), onto(a, 'center')).tabs[0]), ['c', 'b']);
  // One that already has a pane swaps with the one it is dropped on.
  assert.deepEqual(uids(applyDrop(layout, row('b'), onto(a, 'center')).tabs[0]), ['b', 'a']);
  assert.equal(applyDrop(layout, row('a'), onto(a, 'center')), layout);
});

test('an empty pane takes what is dropped anywhere on it', () => {
  const layout = two();
  const [a] = ids(layout.tabs[0]);
  const empty = split(layout, a, 'bottom');
  const [, hole] = ids(empty.tabs[0]);
  assert.deepEqual(uids(applyDrop(empty, row('c'), onto(hole, 'left')).tabs[0]), ['a', 'c', 'b']);
});

test('a pane or session that has a place fills an empty pane and leaves no hole', () => {
  const layout = two();
  const [a, b] = ids(layout.tabs[0]);
  const empty = split(layout, a, 'bottom');
  const [, hole] = ids(empty.tabs[0]);
  for (const source of [pane(b), row('b')])
    for (const zone of ['left', 'top', 'center']) {
      const dropped = applyDrop(empty, source, onto(hole, zone));
      assert.deepEqual(uids(dropped.tabs[0]), ['a', 'b']);
      assert.equal(dropped.tabs[0].focus, b);
    }
  // From another tab, the tab that it leaves with nothing closes.
  const spare = newTab(open(parseLayout(null), session('a')));
  const [only] = ids(spare.tabs[0]);
  const [other] = ids(spare.tabs[1]);
  assert.deepEqual(applyDrop(spare, pane(only), onto(other, 'left')).tabs.map(uids), [['a']]);
});

test('a pane dropped on a side moves there, and on the middle swaps', () => {
  const layout = two();
  const [a, b] = ids(layout.tabs[0]);
  assert.deepEqual(uids(applyDrop(layout, pane(b), onto(a, 'left')).tabs[0]), ['b', 'a']);
  assert.deepEqual(uids(applyDrop(layout, pane(b), onto(a, 'center')).tabs[0]), ['b', 'a']);
  assert.equal(applyDrop(layout, pane(a), onto(a, 'left')), layout);
});

test('a drop on a tab fills its empty pane, or splits its focused one', () => {
  const layout = two();
  const [, b] = ids(layout.tabs[0]);
  const spare = newTab(layout);
  const tab = {kind: 'tab', tabId: spare.tabs[1].id};

  const moved = applyDrop(spare, pane(b), tab);
  assert.deepEqual(moved.tabs.map(uids), [['a'], ['b']]);
  assert.equal(moved.current, tab.tabId);

  const added = applyDrop(moved, row('c'), tab);
  assert.deepEqual(added.tabs.map(uids), [['a'], ['b', 'c']]);

  // A pane stays where it is when dropped on its own tab.
  assert.equal(applyDrop(layout, pane(b), {kind: 'tab', tabId: layout.current}), layout);
});

test('a drop on something that is gone changes nothing', () => {
  const layout = two();
  assert.equal(applyDrop(layout, row('c'), onto('gone', 'left')), layout);
  assert.equal(applyDrop(layout, pane('gone'), onto(ids(layout.tabs[0])[0], 'left')), layout);
  assert.equal(applyDrop(layout, row('c'), {kind: 'tab', tabId: 'gone'}), layout);
});

test('what is dropped on a browser goes beside it', () => {
  const layout = openBrowser(open(parseLayout(null), session('a')), 'g');
  const browser = browserPane(layout, 'g').pane;
  const onMiddle = applyDrop(layout, row('c'), onto(browser.id, 'center'));
  assert.equal(browserPane(onMiddle, 'g').pane, browser);
  assert.deepEqual(uids(onMiddle.tabs[0]), ['a', '-', 'c']);

  const tab = newTab(openBrowser(parseLayout(null), 'g'), session('a'));
  const onTab = applyDrop(tab, row('c'), {kind: 'tab', tabId: tab.tabs[0].id});
  assert.deepEqual(uids(onTab.tabs[0]), ['-', 'c']);
});
