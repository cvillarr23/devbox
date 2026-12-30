// What the page does with the layout: the keys, what each one does, and which terminals stay in the page.
import assert from 'node:assert/strict';
import test from 'node:test';
import '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/layout/${name}`, import.meta.url).href);
const {commandOf} = await load('keys.js');
const {focusedPane, run} = await load('commands.js');
const {keptWith, keptWithout, onScreenSessions, removedKeys, retitled} = await load('view-model.js');
const {inNewTab, withChildren} = await load('open-model.js');
const {borders, newTab, parseLayout, rects, sessionKey, split, toggleZoom, focusPane, open} =
  await load('layout-model.js');

const session = (uid, title = uid) => ({gateway: 'g1', uid, title});
const fresh = () => open(parseLayout(null), session('a'));
const current = (layout) => layout.tabs.find((tab) => tab.id === layout.current);
const uidFocused = (layout) => focusedPane(layout).session?.uid ?? null;

/** a on the left, b on the right with the focus. */
const two = () => {
  const layout = fresh();
  return split(layout, focusedPane(layout).id, 'right', session('b'));
};

const press = (key, mods = '', code = '') => ({
  key,
  code,
  metaKey: mods.includes('meta'),
  ctrlKey: mods.includes('ctrl'),
  altKey: mods.includes('alt'),
  shiftKey: mods.includes('shift'),
});

test('the macOS keys', () => {
  const of = (...args) => commandOf(press(...args), true);
  assert.deepEqual(of('d', 'meta'), {name: 'split', to: 'right'});
  assert.deepEqual(of('D', 'meta shift'), {name: 'split', to: 'bottom'});
  assert.deepEqual(of('W', 'meta shift'), {name: 'close'});
  assert.deepEqual(of('t', 'meta'), {name: 'new-tab'});
  assert.deepEqual(of('T', 'meta shift'), {name: 'to-new-tab'});
  assert.deepEqual(of('{', 'meta shift', 'BracketLeft'), {name: 'tab', to: -1});
  assert.deepEqual(of('}', 'meta shift', 'BracketRight'), {name: 'tab', to: 1});
  assert.deepEqual(of('ArrowLeft', 'meta alt'), {name: 'focus', to: 'left'});
  assert.deepEqual(of('ArrowUp', 'meta alt shift'), {name: 'swap', to: 'up'});
  assert.deepEqual(of('ArrowDown', 'meta ctrl'), {name: 'resize', to: 'down'});
  assert.deepEqual(of('Enter', 'meta shift'), {name: 'zoom'});
});

test('the Linux keys', () => {
  const of = (...args) => commandOf(press(...args), false);
  assert.deepEqual(of('D', 'ctrl shift'), {name: 'split', to: 'right'});
  assert.deepEqual(of('S', 'ctrl shift'), {name: 'split', to: 'bottom'});
  assert.deepEqual(of('W', 'ctrl shift'), {name: 'close'});
  assert.deepEqual(of('T', 'ctrl shift'), {name: 'new-tab'});
  assert.deepEqual(of('M', 'ctrl shift'), {name: 'to-new-tab'});
  assert.deepEqual(of('PageUp', 'ctrl'), {name: 'tab', to: -1});
  assert.deepEqual(of('PageDown', 'ctrl'), {name: 'tab', to: 1});
  assert.deepEqual(of('ArrowRight', 'ctrl shift'), {name: 'focus', to: 'right'});
  assert.deepEqual(of('ArrowRight', 'ctrl shift alt'), {name: 'swap', to: 'right'});
  assert.deepEqual(of('ArrowLeft', 'alt shift'), {name: 'resize', to: 'left'});
  assert.deepEqual(of('Enter', 'ctrl shift'), {name: 'zoom'});
});

test('keys the terminal, the sidebar and the clipboard need are not taken', () => {
  for (const isMac of [true, false]) {
    for (const event of [press('d', 'ctrl'), press('c', 'ctrl'), press('Escape'), press('ArrowUp'), press('Enter')])
      assert.equal(commandOf(event, isMac), null);
  }
  for (const letter of ['c', 'v', 'j', 'e']) {
    assert.equal(commandOf(press(letter, 'meta'), true), null);
    assert.equal(commandOf(press(letter.toUpperCase(), 'ctrl shift'), false), null);
  }
  assert.equal(commandOf(press('w', 'meta'), true), null);
});

test('split, focus, swap, zoom and close act on the focused pane', () => {
  let layout = two();
  assert.equal(uidFocused(layout), 'b');
  layout = run(layout, {name: 'focus', to: 'left'});
  assert.equal(uidFocused(layout), 'a');
  assert.equal(run(layout, {name: 'focus', to: 'left'}), layout);

  const swapped = run(layout, {name: 'swap', to: 'right'});
  assert.equal(uidFocused(swapped), 'a');
  assert.ok(rects(current(swapped)).find((box) => box.id === focusedPane(swapped).id).x > 0);
  assert.equal(run(layout, {name: 'swap', to: 'up'}), layout);

  assert.equal(current(run(layout, {name: 'zoom'})).zoomed, focusedPane(layout).id);
  assert.equal(rects(current(run(layout, {name: 'split', to: 'bottom'}))).length, 3);
  assert.equal(uidFocused(run(layout, {name: 'close'})), 'b');
});

test('the resize keys move the nearest border of that direction by 5 per cent', () => {
  let layout = two(); // the focus is on the right
  layout = run(layout, {name: 'resize', to: 'left'});
  assert.ok(Math.abs(borders(current(layout))[0].x - 0.45) < 1e-9);
  layout = run(layout, {name: 'resize', to: 'right'});
  assert.ok(Math.abs(borders(current(layout))[0].x - 0.5) < 1e-9);
  assert.equal(run(layout, {name: 'resize', to: 'up'}), layout);

  layout = run(layout, {name: 'split', to: 'bottom'});
  layout = run(layout, {name: 'resize', to: 'down'});
  layout = run(layout, {name: 'resize', to: 'left'});
  const [outer, inner] = borders(current(layout));
  assert.ok(Math.abs(inner.y - 0.55) < 1e-9);
  assert.ok(Math.abs(outer.x - 0.45) < 1e-9);
});

test('new tab, next tab and move to a new tab', () => {
  let layout = run(two(), {name: 'new-tab'});
  assert.equal(layout.tabs.length, 2);
  assert.equal(uidFocused(layout), null);
  layout = run(layout, {name: 'tab', to: 1}); // around to the first
  assert.equal(layout.current, layout.tabs[0].id);
  layout = run(layout, {name: 'tab', to: -1});
  assert.equal(layout.current, layout.tabs[1].id);

  const moved = run(two(), {name: 'to-new-tab'});
  assert.equal(moved.tabs.length, 2);
  assert.equal(uidFocused(moved), 'b');
  const alone = fresh();
  assert.equal(run(alone, {name: 'to-new-tab'}), alone);
});

test('the sessions on screen are those of the current tab, or the zoomed one', () => {
  const layout = two();
  const uids = (each) => onScreenSessions(each).map((s) => s.uid);
  assert.deepEqual(uids(layout), ['a', 'b']);
  assert.deepEqual(uids(toggleZoom(layout, focusedPane(layout).id)), ['b']);
  assert.deepEqual(uids(newTab(layout)), []);
});

test('a terminal is kept once it was shown, and twenty saved panes mount only those on screen', () => {
  let layout = fresh();
  for (let i = 1; i < 20; i++) layout = newTab(layout, session(`s${i}`));
  const kept = keptWith([], onScreenSessions(layout));
  assert.deepEqual(
    kept.map((s) => s.uid),
    ['s19'],
  );
  assert.equal(keptWith(kept, onScreenSessions(layout)), kept);
  const more = keptWith(kept, onScreenSessions(run(layout, {name: 'tab', to: 1})));
  assert.deepEqual(
    more.map((s) => s.uid),
    ['s19', 'a'],
  );
  assert.deepEqual(keptWithout(more, [sessionKey(session('a'))]), kept);
  assert.equal(keptWithout(more, ['gone']), more);
});

test('a closed pane lets its terminal go; a replaced session is only parked', () => {
  const layout = two();
  assert.deepEqual(removedKeys(layout, run(layout, {name: 'close'})), [sessionKey(session('b'))]);
  assert.deepEqual(removedKeys(layout, focusPane(layout, focusedPane(layout).id)), []);
});

test('saved titles follow the sessions, and nothing else changes', () => {
  const layout = two();
  const titles = (s) => (s.uid === 'a' ? 'New title' : null);
  const next = retitled(layout, titles);
  assert.equal(onScreenSessions(next)[0].title, 'New title');
  assert.equal(onScreenSessions(next)[1].title, 'b');
  assert.equal(retitled(next, titles), next);
});

const gatewayOf = (...nodes) => [{gateway: 'g1', label: 'Work', nodes}];
const PM = {uid: 'p', name: 'pm', title: 'PM', children: ['one', 'two', 'sh', 'lost']};
const TREE = gatewayOf(
  PM,
  {uid: 'c1', name: 'one', title: 'First'},
  {uid: 'c2', name: 'two'},
  {uid: 's', name: 'sh', kind: 'shell'},
  {uid: 'l', name: 'lost', parent_gone: true},
);

test('a PM opens with its agent children, in a tab of its own', () => {
  const layout = withChildren(parseLayout(null), TREE, {gateway: 'g1', uid: 'p'});
  assert.equal(layout.tabs.length, 1);
  assert.deepEqual(
    onScreenSessions(layout).map((s) => s.title),
    ['PM', 'First', 'two'],
  );
  assert.equal(withChildren(fresh(), TREE, {gateway: 'g1', uid: 'p'}).tabs.length, 2);
  const none = fresh();
  assert.equal(withChildren(none, TREE, {gateway: 'g1', uid: 'gone'}), none);
});

test('a session opens in a new tab, and the first one needs no empty tab before it', () => {
  const key = {gateway: 'g1', uid: 'c1'};
  assert.equal(inNewTab(parseLayout(null), TREE, key).tabs.length, 1);
  assert.equal(inNewTab(fresh(), TREE, key).tabs.length, 2);
});

const holding = (uid) => open(parseLayout(null), {gateway: 'g1', uid, title: uid});
const tabUids = (layout) => layout.tabs.map((tab) => onScreenSessions({...layout, current: tab.id}).map((s) => s.uid));

test('a PM that is the only thing open leaves no empty tab behind', () => {
  const key = {gateway: 'g1', uid: 'p'};
  assert.deepEqual(tabUids(withChildren(holding('p'), TREE, key)), [['p', 'c1', 'c2']]);
  assert.deepEqual(tabUids(inNewTab(holding('p'), TREE, key)), [['p']]);
  // The tabs that the PM and its child leave empty go, also when the child's was the last one.
  const spread = newTab(holding('p'), {gateway: 'g1', uid: 'c1', title: 'c1'});
  assert.deepEqual(tabUids(withChildren(spread, TREE, key)), [['p', 'c1', 'c2']]);
  // An empty tab the user made stays.
  const kept = newTab(holding('p'));
  assert.deepEqual(tabUids(inNewTab(kept, TREE, key)), [[], ['p']]);
});
