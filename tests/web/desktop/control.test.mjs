// What the desktop app's page does for scripts on the control socket. The Rust core has the socket's tests.
import assert from 'node:assert/strict';
import {readFileSync, readdirSync} from 'node:fs';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const ui = new URL('../../../desktop/app/ui/', import.meta.url);
const load = (name) => import(new URL(name, ui).href);
const {html, useState} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const {perform} = await load('control/control-model.js');
const {answer} = await load('control/use-control.js');
const {focusedPane, currentTab} = await load('layout/commands.js');
const {newTab, open, parseLayout, split, toggleZoom} = await load('layout/layout-model.js');
const {panesOf} = await load('layout/layout-tree.js');

const node = (uid) => ({uid, name: uid, title: `The ${uid}`, children: []});
const gateways = [{gateway: 'g1', label: 'home', stale: false, nodes: ['a', 'b', 'c'].map(node)}];
const session = (uid) => ({gateway: 'g1', uid, title: uid});

/** a in the only pane. */
const one = () => open(parseLayout(null), session('a'));
const ask = (layout, method, params = {}, uncovered = true) =>
  perform({layout, gateways, uncovered}, {id: 1, method, params});
const openParams = (uid, split = 'tab', focus = false) => ({gateway: 'g1', uid, split, focus});
const uids = (tab) => panesOf(tab.root).map((pane) => pane.session?.uid ?? null);

test('a split opens beside the focused pane, which keeps the keyboard', () => {
  const before = one();
  const {layout, result, reveal} = ask(before, 'session.open', openParams('b', 'right'));
  assert.deepEqual(uids(currentTab(layout)), ['a', 'b']);
  assert.equal(currentTab(layout).root.axis, 'row');
  assert.equal(focusedPane(layout).session.uid, 'a');
  assert.ok(!reveal);
  const {pane, existing} = result;
  assert.deepEqual(pane.session, {gateway: 'g1', uid: 'b', title: 'The b'});
  assert.deepEqual([pane.tab, pane.focused, pane.on_screen, existing], [layout.current, false, true, false]);
  const below = ask(before, 'session.open', openParams('b', 'down')).layout;
  assert.equal(currentTab(below).root.axis, 'column');
});

test('a tab opens in the background', () => {
  const before = one();
  const {layout, result} = ask(before, 'session.open', openParams('b'));
  assert.equal(layout.tabs.length, 2);
  assert.equal(layout.current, before.current);
  assert.deepEqual([result.pane.focused, result.pane.on_screen], [false, false]);
});

test('with the focus the session comes into view', () => {
  for (const place of ['tab', 'right']) {
    const {layout, result, reveal} = ask(one(), 'session.open', openParams('b', place, true), false);
    assert.equal(focusedPane(layout).session.uid, 'b');
    assert.deepEqual([result.pane.focused, result.pane.on_screen, reveal], [true, true, true]);
  }
});

test('a zoomed pane stays zoomed, and the answer says that the new one is hidden', () => {
  const base = one();
  const two = split(base, focusedPane(base).id, 'right', session('b'));
  const before = toggleZoom(two, focusedPane(two).id);
  const {layout, result} = ask(before, 'session.open', openParams('c', 'right'));
  assert.equal(currentTab(layout).zoomed, currentTab(before).zoomed);
  assert.equal(result.pane.on_screen, false);
});

test('an open session stays in its pane', () => {
  const before = newTab(one(), session('b'));
  const {layout, result} = ask(before, 'session.open', openParams('a', 'right'));
  assert.equal(layout.current, before.current);
  assert.deepEqual(layout.tabs, before.tabs);
  assert.equal(result.existing, true);
  const focused = ask(before, 'session.focus', {gateway: 'g1', uid: 'a'});
  assert.equal(focusedPane(focused.layout).session.uid, 'a');
  assert.ok(focused.reveal && focused.result.existing);
});

test('focus opens a tab for a session without a pane', () => {
  const {layout} = ask(one(), 'session.focus', {gateway: 'g1', uid: 'c'});
  assert.equal(layout.tabs.length, 2);
  assert.equal(focusedPane(layout).session.uid, 'c');
});

test('the first session takes the place of the empty pane', () => {
  for (const place of ['tab', 'right', 'down']) {
    const {layout} = ask(parseLayout(null), 'session.open', openParams('a', place));
    assert.deepEqual(layout.tabs.map(uids), [['a']], place);
  }
});

test('panes are listed, split and closed without moving the focus', () => {
  const before = one();
  const first = focusedPane(before).id;
  const added = ask(before, 'pane.split', {to: 'down'});
  assert.equal(focusedPane(added.layout).id, first);
  assert.equal(added.result.pane.session, null);
  const {panes} = ask(added.layout, 'pane.list').result;
  assert.deepEqual(
    panes.map(({id, focused, on_screen}) => [id, focused, on_screen]),
    [
      [first, true, true],
      [added.result.pane.id, false, true],
    ],
  );
  const covered = ask(added.layout, 'pane.list', {}, false).result.panes;
  assert.ok(covered.every((pane) => !pane.on_screen));
  const closed = ask(added.layout, 'pane.close', {pane: added.result.pane.id});
  assert.deepEqual(uids(currentTab(closed.layout)), ['a']);
  assert.deepEqual(closed.result, {});
  const last = ask(added.layout, 'pane.close', {pane: first});
  assert.equal(focusedPane(last.layout).id, added.result.pane.id);
});

test('what can’t be done is refused and changes nothing', () => {
  let full = one();
  for (let i = 0; i < 15; i += 1) full = ask(full, 'pane.split', {to: i % 2 ? 'down' : 'right'}).layout;
  const cases = [
    [one(), 'session.open', openParams('z'), 'not-found'],
    [one(), 'session.focus', {gateway: 'g2', uid: 'a'}, 'not-found'],
    [one(), 'pane.split', {pane: 'none', to: 'right'}, 'not-found'],
    [one(), 'pane.close', {pane: 'none'}, 'not-found'],
    [full, 'pane.split', {to: 'right'}, 'full'],
    [full, 'session.open', openParams('b', 'right'), 'full'],
    [one(), 'prompt.answer', {}, 'unknown-method'],
    [one(), 'constructor', {}, 'unknown-method'],
  ];
  for (const [layout, method, params, code] of cases) {
    const done = ask(layout, method, params);
    assert.equal(done.error?.code, code, method);
    assert.equal(done.layout, layout);
  }
  const loading = perform({layout: one(), gateways: null, uncovered: true}, {method: 'pane.list', params: {}});
  assert.equal(loading.error.code, 'not-ready');
});

test('two requests in one turn work on each other’s layout, with the page’s own state', () => {
  const answers = [];
  function Page() {
    const [layout, setLayout] = useState(one());
    const panes = {shown: true, apply: (change) => setLayout(change)};
    if (!answers.length) {
      const window = {panes, gateways, reveal: () => {}};
      answers.push(answer(window, {method: 'pane.split', params: {to: 'right'}}));
      answers.push(answer(window, {method: 'pane.list', params: {}}));
    }
    return html`
      <p>${panesOf(layout.tabs[0].root).length}</p>
    `;
  }
  render(html`
    <${Page} />
  `);
  assert.equal(answers[1].result.panes.length, 2);
});

test('before the layout is loaded the window is not ready', () => {
  const window = {panes: {shown: true, apply: () => {}}, gateways, reveal: () => {}};
  assert.equal(answer(window, {method: 'pane.list', params: {}}).error.code, 'not-ready');
});

test('nothing here can act as the user on a gateway', () => {
  const folder = new URL('control/', ui);
  const source = readdirSync(folder)
    .map((name) => readFileSync(new URL(name, folder), 'utf8'))
    .join('\n');
  const imports = [...source.matchAll(/from '([^']+)'/g)].map(([, from]) => from);
  assert.deepEqual(
    imports.filter((from) => /prompts|messages|gateways|terminal|sidebar/.test(from)),
    [],
  );
  const commands = [...source.matchAll(/invoke\('(\w+)'/g)].map(([, command]) => command);
  assert.deepEqual(commands.sort(), ['control_reply', 'control_watch']);
});
