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
const palette = (name) => import(new URL(`../../../desktop/app/ui/palette/${name}`, import.meta.url).href);
const {COMMANDS} = await palette('commands.js');
const {resolveKeymap, commandForEvent} = await palette('keymap.js');
const actions = await load('action-model.js');
const rowActions = await load('actions.js');
const {actionItems, attentionCommand} = await import('../../../app/web/ui/session/session-actions.js');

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
  assert.equal(model.findNode(two, {gateway: 'g2', uid: 'uid-api'}).gatewayLabel, 'Home');
  assert.equal(model.findNode(two, {gateway: 'g2', uid: 'uid-api'}).node.name, 'api');
  assert.equal(model.findNode(two, {gateway: 'g3', uid: 'uid-api'}), null);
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
  assert.equal(model.newestWaiting(waiting).key, 'y');
  assert.equal(model.newestWaiting([]), null);
});

test('a waiting key focuses the terminal when the only waiting session is already open', () => {
  const waiting = [{key: 'g1/a', gateway: 'g1', node: {uid: 'a'}}];
  const opened = [];
  let focused = 0;
  const options = (openKey) => ({openKey, onOpen: (session) => opened.push(session), onFocus: () => focused++});
  assert.equal(model.followWaiting(waiting, options('g1/a')), true);
  assert.deepEqual(opened, [{gateway: 'g1', uid: 'a'}]);
  assert.equal(focused, 1);
  assert.equal(model.followWaiting(waiting, {...options('g1/b'), newest: true}), true);
  assert.equal(focused, 1);
  assert.equal(model.followWaiting([], options('g1/a')), false);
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
const commandOf = (event, isMac) => commandForEvent(resolveKeymap(COMMANDS, {}, isMac), event);

test('the sidebar shortcuts leave Ctrl and a letter to the terminal', () => {
  assert.equal(commandOf(press('j', 'meta'), true), 'session.next-attention');
  assert.equal(commandOf(press('J', 'ctrl shift'), false), 'session.next-attention');
  assert.equal(commandOf(press('e', 'meta shift'), true), 'sidebar.focus');
  assert.equal(commandOf(press('E', 'ctrl shift'), false), 'sidebar.focus');
  for (const held of ['', 'ctrl', 'meta']) assert.equal(commandOf(press('j', held), false), null);
  assert.equal(commandOf(press('j', 'ctrl shift alt'), false), 'session.newest-attention');
  assert.equal(commandOf(press('j', 'ctrl'), true), null);
  assert.equal(commandOf(press('e', 'meta'), true), null);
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

const ids = (items) => items.map((item) => (item === '-' ? '-' : item.id));
const seen = {id: 'seen', icon: 'check', label: 'Mark as seen'};

test('a row offers the attention actions, restart and kill, and nothing the app can’t do', () => {
  const needs = node('a', {attention: at('needs', 1, {reason: 'question', rev: 4})});
  assert.deepEqual(ids(actionItems(needs, {hide: actions.HIDDEN, extra: [seen]})), [
    'snooze-1h',
    'snooze-tomorrow',
    'snooze-next',
    'dismiss',
    '-',
    'restart',
    'seen',
    '-',
    'kill',
  ]);
  const idle = node('b', {attention: at('idle', 1)});
  assert.deepEqual(ids(actionItems(idle, {hide: actions.HIDDEN})), ['nudge', '-', 'restart', '-', 'kill']);
});

test('marking as seen is offered for what has not been seen and asks for attention', () => {
  const unseen = node('a', {attention: at('needs', 1, {rev: 4})});
  assert.equal(actions.isUnseen(unseen), true);
  assert.deepEqual(actions.markSeen(unseen), {action: 'seen', base_rev: 4});
  assert.equal(actions.isUnseen(node('a', {attention: at('needs', 1, {seen_at: 9})})), false);
  assert.equal(actions.isUnseen(node('a', {attention: at('idle', 1)})), false);
  assert.equal(actions.isUnseen(node('a')), false);
});

const core = (outcome) => {
  const asked = [];
  const call =
    (name) =>
    (...args) => {
      asked.push([name, ...args]);
      return outcome(name);
    };
  return {
    asked,
    ...Object.fromEntries(['attention', 'message', 'reconnect', 'end', 'needs', 'sessions'].map((n) => [n, call(n)])),
  };
};

test('actions name the session by gateway and uid, and a dismiss carries the rev it saw', async () => {
  const fake = core(async (name) => (name === 'sessions' ? [node('a', {pr_list: [{ref: 'o/r#1', url: 'u'}]})] : {}));
  const calls = actions.callsFor(fake, 'g1');
  const target = node('a', {attention: at('needs', 1, {rev: 4})});
  await attentionCommand('dismiss', target, {calls});
  await calls.reconnect(target, {force: true});
  await calls.kill(target);
  const [listed] = await calls.listSessions();
  assert.equal(listed.pr_list[0].url, undefined);
  const at1 = {gateway: 'g1', uid: 'uid-a'};
  assert.deepEqual(fake.asked, [
    ['attention', at1, {action: 'dismiss', base_rev: 4}],
    ['reconnect', at1],
    ['end', at1],
    ['sessions', 'g1'],
  ]);
});

test('Nudge writes to the session, and Tell PM to its parent', async () => {
  const fake = core(async () => ({}));
  const calls = actions.callsFor(fake, 'g1');
  await attentionCommand('nudge', node('a'), {calls});
  await attentionCommand('tellPm', node('a'), {calls, pm: node('pm')});
  const sent = fake.asked.map(([name, at, message]) => [name, at.uid, message.kind]);
  assert.deepEqual(sent, [
    ['message', 'uid-a', 'question'],
    ['message', 'uid-pm', 'update'],
  ]);
  const stalled = node('a', {attention: at('soon', 1, {reason: 'stalled'})});
  assert.ok(ids(actionItems(stalled, {hide: actions.HIDDEN})).includes('nudge'));
});

test('row menu ids follow the row menu rules, including idle and shell rows', () => {
  const pm = node('pm');
  const working = node('a', {attention: at('idle', 1)});
  const workingIds = actions.rowMenuIds(working, pm);
  assert.ok(workingIds.includes('nudge'));
  assert.ok(!workingIds.includes('dismiss'));
  assert.ok(!workingIds.includes('snooze-1h'));

  const needs = node('a', {attention: at('needs', 1, {reason: 'question'})});
  assert.ok(actions.rowMenuIds(needs, pm).includes('dismiss'));
  const seen = node('a', {attention: at('needs', 1, {reason: 'question', seen_at: 2})});
  assert.ok(actions.rowMenuIds(seen, pm).includes('unseen'));

  const done = node('a', {attention: at('idle', 1, {reason: 'done'})});
  assert.ok(actions.rowMenuIds(done, pm).includes('tellPm'));
  const shell = node('a', {kind: 'shell', attention: at('idle', 1)});
  assert.ok(!actions.rowMenuIds(shell, pm).includes('nudge'));
});

test('live PM lookup finds the parent on the gateway', () => {
  const pm = node('pm');
  const child = node('a', {parent: 'pm'});
  assert.equal(actions.livePm(child, gateway([pm, child])), pm);
  assert.equal(actions.livePm(child, gateway([child])), null);
});

test('restarting a session uses the shared in-flight guard', async () => {
  const asked = [];
  let resolve;
  const fake = {
    reconnect: (at) => {
      asked.push(at);
      return new Promise((done) => (resolve = done));
    },
  };
  const first = actions.restartSessionFor(fake, 'g1', node('a'));
  const second = actions.restartSessionFor(fake, 'g1', node('a'));
  assert.equal(await second, false);
  assert.deepEqual(asked, [{gateway: 'g1', uid: 'uid-a'}]);
  resolve();
  assert.equal(await first, true);
});

test('a refused action says why, and a change made meanwhile is a 409', async () => {
  const refused = (problem) =>
    actions
      .callsFor(
        core(() => Promise.reject(problem)),
        'g1',
      )
      .kill(node('a'));
  await assert.rejects(refused({kind: 'stale'}), {status: 409});
  await assert.rejects(refused({kind: 'ended'}), {message: 'This session has ended.'});
});

test('the end dialog names the gateway and counts the children that keep running', () => {
  const nodes = [
    node('pm', {children: ['one', 'two', 'shell']}),
    node('one'),
    node('two'),
    node('shell', {kind: 'shell'}),
  ];
  const shown = gateway(nodes);
  assert.equal(actions.endNote(nodes[0], shown), 'It is on the gateway Work. Its 2 child sessions keep running.');
  assert.equal(actions.endNote(nodes[1], shown), 'It is on the gateway Work.');
});

test('a greyed row has no menu', () => {
  const tree = (stale) => {
    const shown = gateway([node('api')], {stale});
    const rows = model.rowsOf(shown, model.remember(new Map(), [shown]), new Set());
    return render(html`
      <${GatewayTree} gateway=${shown} rows=${rows} openKey=${null} now=${0} />
    `);
  };
  assert.match(tree(false), /Session actions/);
  assert.doesNotMatch(tree(true), /Session actions/);
});

test('a row offers New child session except for a scratch shell', () => {
  let asked = null;
  const onStart = (gateway, node) => {
    asked = [gateway, node.uid];
  };
  const withChild = rowActions.rowExtra({
    node: node('pm'),
    gateway: 'g1',
    calls: {},
    onStart,
  });
  assert.deepEqual(
    withChild.map((item) => item.label),
    ['New child session…'],
  );
  withChild[0].run();
  assert.deepEqual(asked, ['g1', 'uid-pm']);
  assert.deepEqual(rowActions.rowExtra({node: node('sh', {kind: 'shell'}), gateway: 'g1', calls: {}, onStart}), []);
});

test('a session offers each port it listens on, once, when the gateway can open them', () => {
  const asked = [];
  const ports = [
    {port: 5173, address: '127.0.0.1', command: 'vite'},
    {port: 5173, address: '::1', command: 'vite'},
    {port: 8000, address: '0.0.0.0', command: ''},
  ];
  const items = rowActions.portItems(node('api', {ports}), {ports: true}, (port) => asked.push(port));
  assert.deepEqual(
    items.map((item) => item.label),
    ['Open port 5173', 'Open port 8000'],
  );
  items[1].run();
  assert.deepEqual(asked, [8000]);
  assert.deepEqual(
    rowActions.portItems(node('api', {ports}), {ports: false}, () => {}),
    [],
  );
  assert.deepEqual(
    rowActions.portItems(node('api', {ports: null}), {ports: true}, () => {}),
    [],
  );
});
