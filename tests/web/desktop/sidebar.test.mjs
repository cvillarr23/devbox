// The desktop app's sidebar: the tree it builds from each gateway's nodes, the order it keeps and what a
// row says. The Rust core has its own tests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/sidebar/${name}`, import.meta.url).href);
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const model = await load('sidebar-model.js');
const {GatewayTree} = await load('session-tree.js');
const {NeedsYou} = await load('needs-you.js');
const keys = await load('keys.js');

const node = (name, changes) => ({name, uid: `uid-${name}`, children: [], kind: '', parent: '', ...changes});
const at = (level, since, changes) => ({level, since, reason: 'working', steps: [], ...changes});
const gateway = (nodes, changes) => ({
  gateway: 'g1',
  label: 'Work',
  stale: false,
  lastSeen: null,
  nodes,
  ...changes,
});
const rowsOf = (nodes, folded = new Set(), memory = model.remember(new Map(), [gateway(nodes)])) =>
  model.rowsOf(gateway(nodes), memory, folded);
const names = (rows) => rows.map((row) => `${'  '.repeat(row.depth)}${row.node.name}`);

test('children sit under their PM at every depth, shells too', () => {
  const rows = rowsOf([
    node('pm', {children: ['kid', 'shell']}),
    node('kid', {parent: 'pm', children: ['grandkid']}),
    node('grandkid', {parent: 'kid'}),
    node('shell', {parent: 'pm', kind: 'shell'}),
  ]);
  assert.deepEqual(names(rows), ['pm', '  kid', '    grandkid', '  shell']);
  assert.equal(rows[0].childCount, 2);
});

test('a detached session is top-level, and one whose parent is gone says so', () => {
  const rows = rowsOf([
    node('pm'),
    node('detached'),
    node('left', {parent: 'ended', parent_gone: true}),
    node('unlisted', {parent: 'nobody'}),
  ]);
  assert.deepEqual(names(rows), ['detached', 'left', 'pm', 'unlisted']);
  assert.deepEqual(
    rows.map((row) => row.orphan),
    [false, true, false, true],
  );
});

test('sessions that name each other as children are all still listed', () => {
  const rows = rowsOf([node('a', {children: ['b']}), node('b', {children: ['a']})]);
  assert.deepEqual(names(rows), ['a', '  b']);
});

test('the most urgent subtree comes first, then the oldest, then by name', () => {
  const rows = rowsOf([
    node('idle', {attention: at('idle', 1)}),
    node('newer', {attention: at('needs', 20)}),
    node('older', {attention: at('needs', 10)}),
    node('pm', {attention: at('ontrack', 5), children: ['urgent']}),
    node('urgent', {parent: 'pm', attention: at('needs', 30)}),
    node('b', {attention: at('check', 3)}),
    node('a', {attention: at('check', 3)}),
  ]);
  assert.deepEqual(names(rows), ['pm', '  urgent', 'older', 'newer', 'a', 'b', 'idle']);
});

test('a row moves when its level changes, and on nothing else', () => {
  const first = [node('a', {attention: at('needs', 10)}), node('b', {attention: at('needs', 20)})];
  const memory = model.remember(new Map(), [gateway(first)]);
  // Another reason at the same level starts again, and both work on.
  const later = [
    node('a', {attention: at('needs', 99, {reason: 'ci_red'}), last_activity_at: 99}),
    node('b', {attention: at('needs', 20), last_activity_at: 100}),
  ];
  const kept = model.remember(memory, [gateway(later)]);
  assert.deepEqual(names(rowsOf(later, new Set(), kept)), ['a', 'b']);
  const moved = [node('a', {attention: at('check', 99)}), later[1]];
  assert.deepEqual(names(rowsOf(moved, new Set(), model.remember(kept, [gateway(moved)]))), ['b', 'a']);
});

test('a folded PM hides what is below and shows the most urgent level of it', () => {
  const nodes = [
    node('pm', {attention: at('ontrack', 1), children: ['kid']}),
    node('kid', {parent: 'pm', attention: at('needs', 2)}),
  ];
  const folded = rowsOf(nodes, new Set([model.keyOf({gateway: 'g1', uid: 'uid-pm'})]));
  assert.deepEqual(names(folded), ['pm']);
  assert.deepEqual([folded[0].open, folded[0].level], [false, 'needs']);
  assert.equal(rowsOf(nodes)[0].level, 'ontrack');
});

test('equal names on two gateways are two sessions', () => {
  const two = [gateway([node('api')]), gateway([node('api')], {gateway: 'g2', label: 'Home'})];
  const memory = model.remember(new Map(), two);
  assert.equal(memory.size, 2);
  assert.equal(model.findSession(two, {gateway: 'g2', uid: 'uid-api'}).gatewayLabel, 'Home');
  assert.equal(model.findSession(two, {gateway: 'g3', uid: 'uid-api'}), null);
});

const tree = (nodes, changes, folded = new Set()) => {
  const shown = gateway(nodes, changes);
  return render(html`
    <${GatewayTree}
      gateway=${shown}
      rows=${model.rowsOf(shown, model.remember(new Map(), [shown]), folded)}
      openKey="g1/uid-api"
      now=${1000000}
      onOpen=${() => {}}
      onToggle=${() => {}}
    />
  `);
};

test('a row says its title, state, branch, PR, unread, environment and ports', () => {
  const out = tree([
    node('api', {
      title: 'Billing API',
      state: 'working',
      branch: 'feat/queue',
      environment: 'docker-box',
      unread: 3,
      connection: 'disconnected',
      ports: [{port: 3000, command: 'node'}],
      prs: [{ref: 'acme/billing#41', url: 'https://github.com/acme/billing/pull/41', lifecycle: 'ready'}],
      attention: at('needs', 990000, {reason: 'pr_ready', ref: 'acme/billing#41'}),
    }),
  ]);
  for (const text of ['Billing API', 'working', 'feat/queue', 'billing#41', 'docker-box', ':3000', 'disconnected'])
    assert.ok(out.includes(text), text);
  assert.match(out, /title="3 unread messages"/);
  assert.match(out, /title="feat\/queue"/);
  assert.match(out, /aria-current="true"/);
  assert.doesNotMatch(out, /href=/); // the app opens no links yet
});

test('a state the reason already says is not repeated', () => {
  const working = tree([node('api', {state: 'working', attention: at('ontrack', 990000)})]);
  assert.equal(working.split('>working<').length - 1, 1);
  const asked = tree([node('api', {state: 'waiting', attention: at('needs', 990000, {reason: 'question'})})]);
  assert.match(asked, /waiting/);
});

test('a gateway that is out of reach keeps its rows, greyed, under the time it was last seen', () => {
  const out = tree([node('api')], {stale: true, lastSeen: 1700000000});
  assert.match(out, /Work · offline, last seen /);
  assert.match(out, /class="dx-rr ended/);
  assert.doesNotMatch(tree([node('api')]), /offline| ended/);
});

test('a folded PM shows its roll-up counts', () => {
  const nodes = [
    node('pm', {children: ['kid'], rollup: {needs: 1, check: 0, unreaped: 0}}),
    node('kid', {parent: 'pm'}),
  ];
  assert.match(tree(nodes, {}, new Set(['g1/uid-pm'])), /1 needs you/);
  assert.doesNotMatch(tree(nodes), /1 needs you/);
});

const waitingIn = (gateways, memory = model.remember(new Map(), gateways)) =>
  model.needsYou(gateways, memory).map((entry) => `${entry.label}/${entry.node.name}`);

test('Needs you lists every gateway in reach, the longest waiting first', () => {
  const work = gateway([
    node('pm', {attention: at('ontrack', 1), children: ['api']}),
    node('api', {parent: 'pm', attention: at('needs', 20)}),
    node('later', {attention: at('needs', 30)}),
    node('check', {attention: at('check', 2)}),
  ]);
  const home = gateway([node('api', {attention: at('needs', 10)})], {gateway: 'g2', label: 'Home'});
  assert.deepEqual(waitingIn([work, home]), ['Home/api', 'Work/api', 'Work/later']);
  assert.deepEqual(waitingIn([work, {...home, stale: true}]), ['Work/api', 'Work/later']);
});

test('a session keeps its place in Needs you over a new reason, and loses it over a new level', () => {
  const nodes = (a) => [node('a', {attention: a}), node('b', {attention: at('needs', 20)})];
  let memory = model.remember(new Map(), [gateway(nodes(at('needs', 10)))]);
  const after = (a) => {
    memory = model.remember(memory, [gateway(nodes(a))]);
    return waitingIn([gateway(nodes(a))], memory);
  };
  assert.deepEqual(after(at('needs', 99, {reason: 'ci_red'})), ['Work/a', 'Work/b']);
  assert.deepEqual(after(at('ontrack', 100)), ['Work/b']);
  assert.deepEqual(after(at('needs', 101)), ['Work/b', 'Work/a']);
});

test('the next one that waits comes after the open one, around to the first', () => {
  const waiting = [{key: 'x'}, {key: 'y'}];
  assert.equal(model.nextWaiting(waiting, 'x').key, 'y');
  assert.equal(model.nextWaiting(waiting, 'y').key, 'x');
  assert.equal(model.nextWaiting(waiting, undefined).key, 'x');
  assert.equal(model.nextWaiting([], 'x'), null);
});

test('a pinned row says its gateway and why', () => {
  const shown = [gateway([node('api', {attention: at('needs', 990000, {reason: 'question'})})])];
  const waiting = model.needsYou(shown, model.remember(new Map(), shown));
  const out = render(html`
    <${NeedsYou} waiting=${waiting} openKey=${null} now=${1000000} onOpen=${() => {}} />
  `);
  assert.match(out, /Needs you · 1/);
  assert.match(out, /question/);
  assert.match(out, />Work</);
});

const press = (key, held = '') => ({
  key,
  metaKey: held.includes('meta'),
  ctrlKey: held.includes('ctrl'),
  shiftKey: held.includes('shift'),
  altKey: held.includes('alt'),
});

test('the shortcuts leave Ctrl and a letter to the terminal', () => {
  assert.equal(keys.shortcutOf(press('j', 'meta'), true), 'next');
  assert.equal(keys.shortcutOf(press('J', 'ctrl shift'), false), 'next');
  assert.equal(keys.shortcutOf(press('e', 'meta shift'), true), 'sidebar');
  assert.equal(keys.shortcutOf(press('E', 'ctrl shift'), false), 'sidebar');
  for (const held of ['', 'ctrl', 'meta', 'ctrl shift alt'])
    assert.equal(keys.shortcutOf(press('j', held), false), null);
  assert.equal(keys.shortcutOf(press('j', 'ctrl'), true), null);
  assert.equal(keys.shortcutOf(press('e', 'meta'), true), null);
});

test('arrows step through the rows and fold what is open', () => {
  assert.equal(keys.rowAfter('ArrowDown', 0, 3), 1);
  assert.equal(keys.rowAfter('ArrowUp', 0, 3), null);
  assert.equal(keys.rowAfter('ArrowDown', 2, 3), null);
  assert.deepEqual(
    ['ArrowLeft', 'ArrowRight'].map((key) => [keys.folds(key, true), keys.folds(key, false)]),
    [
      [true, false],
      [false, true],
    ],
  );
});
