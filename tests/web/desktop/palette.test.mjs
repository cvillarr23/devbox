// The palette's search and the session switcher's order. No DOM, so node tests cover it.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/palette/${name}`, import.meta.url).href);
const {fuzzyScore, rankCommands, rankPalette, rankSessions, sessionsOf} = await load('palette-model.js');
const {availableCommands, COMMAND_BY_ID} = await import(
  new URL('../../../desktop/app/ui/palette/commands.js', import.meta.url).href
);
const {rowMenuIds} = await import(new URL('../../../desktop/app/ui/sidebar/action-model.js', import.meta.url).href);
const {CommandPalette, SessionSwitcher} = await load('palette.js');
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');

const command = (id, title, keywords = []) => ({id, title, group: 'Test', keywords});
const commands = [
  command('layout.split-right', 'Split right', ['split', 'right']),
  command('layout.split-down', 'Split down', ['split', 'down']),
  command('session.new', 'New session', ['new', 'start']),
  command('view.settings', 'Open settings', ['preferences']),
];

const session = (uid, title, changes = {}) => ({
  gateway: 'g1',
  gatewayLabel: 'Work',
  uid,
  name: uid,
  title,
  last_activity_at: 0,
  attention: {level: 'idle', since: 0},
  ...changes,
});

test('commands rank a prefix before a scattered match, and keep the table order for ties', () => {
  assert.deepEqual(
    rankCommands(commands, 'spl').map((item) => item.id),
    ['layout.split-right', 'layout.split-down'],
  );
  assert.deepEqual(
    rankCommands(commands, 'right').map((item) => item.id),
    ['layout.split-right'],
  );
  assert.deepEqual(
    rankCommands(commands, 'set').map((item) => item.id),
    ['view.settings'],
  );
  assert.deepEqual(
    rankCommands(commands, '').map((item) => item.id),
    commands.map((item) => item.id),
  );
});

test('a query matches more than one word across the title and keywords', () => {
  assert.deepEqual(
    rankCommands(commands, 'split right').map((item) => item.id),
    ['layout.split-right'],
  );
  assert.deepEqual(
    rankCommands(commands, 'start new').map((item) => item.id),
    ['session.new'],
  );
});

test('the switcher puts sessions that need the user first, then the most recent', () => {
  const sessions = [
    session('old', 'Old', {last_activity_at: 100}),
    session('waiting-a', 'Waiting A', {
      last_activity_at: 10,
      attention: {level: 'needs', since: 10},
    }),
    session('recent', 'Recent', {last_activity_at: 500}),
    session('waiting-b', 'Waiting B', {
      last_activity_at: 20,
      attention: {level: 'needs', since: 20},
    }),
  ];
  assert.deepEqual(
    rankSessions(sessions, '').map((item) => item.uid),
    ['waiting-b', 'waiting-a', 'recent', 'old'],
  );
  assert.deepEqual(
    rankSessions(sessions, 'wait').map((item) => item.uid),
    ['waiting-b', 'waiting-a'],
  );
});

test('a typed query ranks by match before waiting and recent activity', () => {
  const sessions = [
    session('plain', 'a-plain-thing', {
      last_activity_at: 1000,
      attention: {level: 'needs', since: 1},
    }),
    session('api', 'api', {last_activity_at: 1}),
  ];
  assert.deepEqual(
    rankSessions(sessions, 'api').map((item) => item.uid),
    ['api', 'plain'],
  );
});

test('a separator in a query is matched like any other character', () => {
  assert.notEqual(fuzzyScore('web-12', 'web-12'), null);
  assert.equal(fuzzyScore('web-12', 'web-99'), null);
  assert.deepEqual(
    rankSessions([session('a', 'web-99'), session('b', 'web-12')], 'web-12').map((item) => item.uid),
    ['b'],
  );
});

test('a session is not found by its random uid', () => {
  const hidden = session('fade0001', 'Other', {name: 'worker'});
  assert.deepEqual(rankSessions([hidden], 'fade'), []);
  assert.deepEqual(rankPalette('fade', [], [hidden]), []);
});

test('the command palette lists matching commands and sessions together', () => {
  const sessions = [
    session('s1', 'acme web fix', {last_activity_at: 10}),
    session('s2', 'other', {last_activity_at: 20}),
  ];
  const items = rankPalette('web', commands, sessions);
  assert.deepEqual(
    items.map((item) => `${item.kind}:${item.command?.id ?? item.session.uid}`),
    ['session:s1'],
  );
  const all = rankPalette('', commands, rankSessions(sessions, ''));
  assert.deepEqual(
    all.slice(0, 4).map((item) => item.kind),
    ['command', 'command', 'command', 'command'],
  );
  assert.deepEqual(
    all.slice(4).map((item) => item.session.uid),
    ['s2', 's1'],
  );
});

test('the gateways are flattened into the sessions the switcher searches', () => {
  const gateways = [
    {
      gateway: 'g1',
      label: 'Work',
      stale: false,
      nodes: [{uid: 'a', name: 'a', title: 'Alpha', attention: {level: 'idle'}, last_activity_at: 7}],
    },
  ];
  const list = sessionsOf(gateways);
  assert.equal(list.length, 1);
  assert.equal(list[0].gateway, 'g1');
  assert.equal(list[0].gatewayLabel, 'Work');
  assert.equal(list[0].title, 'Alpha');
  assert.equal(list[0].last_activity_at, 7);
});

test('commands that need a pane or a focused session are left out when there is none', () => {
  const visible = availableCommands({panesVisible: true, currentSession: null, newNode: null});
  assert.ok(visible.some((item) => item.id === 'layout.split-right'));
  assert.ok(!visible.some((item) => item.id === 'session.kill'));
  const focused = availableCommands({
    panesVisible: true,
    currentSession: {node: {kind: 'agent', children: ['kid']}, unseen: true},
  });
  assert.ok(focused.some((item) => item.id === 'layout.split-right'));
  assert.ok(focused.some((item) => item.id === 'session.kill'));
  assert.ok(focused.some((item) => item.id === 'session.add-child'));
  assert.ok(focused.some((item) => item.id === 'session.open-with-children'));
  assert.ok(focused.some((item) => item.id === 'session.mark-seen'));
  const shell = availableCommands({panesVisible: false, currentSession: {node: {kind: 'shell'}, unseen: false}});
  assert.ok(!shell.some((item) => item.id === 'layout.split-right'));
  assert.ok(!shell.some((item) => item.id === 'session.add-child'));
  assert.ok(!shell.some((item) => item.id === 'session.mark-seen'));
});

test('attention commands follow the row menu, and messages is a command', () => {
  const attentionNode = (attention, kind = 'agent') => ({kind, attention, children: []});
  const ids = (node, pm) =>
    availableCommands({
      panesVisible: true,
      currentSession: {node, unseen: false},
      currentMenuIds: rowMenuIds(node, pm),
    }).map((item) => item.id);
  const working = attentionNode({level: 'idle', reason: 'working', since: 1});
  assert.ok(ids(working).includes('session.nudge'));
  assert.ok(ids(working).includes('session.messages'));
  assert.ok(!ids(working).includes('session.dismiss'));
  assert.ok(!ids(working).includes('session.snooze-1h'));

  const needs = attentionNode({level: 'needs', reason: 'question', since: 1});
  assert.ok(ids(needs).includes('session.dismiss'));
  assert.ok(ids(needs).includes('session.snooze-1h'));
  assert.ok(!ids(needs).includes('session.nudge'));

  const seen = attentionNode({level: 'needs', reason: 'question', since: 1, seen_at: 2});
  assert.ok(ids(seen).includes('session.mark-unseen'));

  const pm = attentionNode({level: 'idle', reason: 'working', since: 1});
  const done = attentionNode({level: 'idle', reason: 'done', since: 1});
  assert.ok(ids(done, pm).includes('session.tell-pm'));
  assert.ok(!ids(done).includes('session.tell-pm'));

  const shell = attentionNode({level: 'needs', reason: 'question', since: 1}, 'shell');
  assert.ok(!ids(shell).includes('session.nudge'));
  assert.ok(!ids(shell).includes('session.messages'));
});

test('the command palette draws its commands and sessions in one list', () => {
  const sessions = [session('s1', 'acme web fix', {last_activity_at: 10})];
  const out = render(html`
    <${CommandPalette}
      commands=${commands}
      sessions=${sessions}
      onRun=${() => {}}
      onPickSession=${() => {}}
      onClose=${() => {}}
      isMac=${true}
      keymap=${{byId: new Map()}}
    />
  `);
  assert.match(out, /Command palette/);
  assert.match(out, /Search commands and sessions/);
  assert.match(out, /Split right/);
  assert.match(out, /acme web fix/);
});

test('the session switcher draws only sessions, with its own label', () => {
  const sessions = [
    session('recent', 'Recent', {last_activity_at: 100}),
    session('waiting', 'Waiting', {last_activity_at: 1, attention: {level: 'needs', since: 1}}),
  ];
  const out = render(html`
    <${SessionSwitcher} sessions=${sessions} onPickSession=${() => {}} onClose=${() => {}} isMac=${false} />
  `);
  assert.match(out, /Session switcher/);
  assert.match(out, /Search sessions/);
  assert.ok(out.indexOf('Waiting') < out.indexOf('Recent'));
});

test('palette commands call the window actions they name', () => {
  const calls = [];
  const record =
    (name) =>
    (...args) =>
      calls.push([name, ...args]);
  const ctx = {
    panesVisible: true,
    layout: record('layout'),
    newSession: record('newSession'),
    spawnPrompt: record('spawnPrompt'),
    addChild: record('addChild'),
    killSession: record('killSession'),
    reconnectSession: record('reconnectSession'),
    openInNewTab: record('openInNewTab'),
    openWithChildren: record('openWithChildren'),
    markSeen: record('markSeen'),
    dismissAttention: record('dismissAttention'),
    snoozeAttention: record('snoozeAttention'),
    markUnseen: record('markUnseen'),
    nudge: record('nudge'),
    tellPm: record('tellPm'),
    toggleMessages: record('toggleMessages'),
    openPalette: record('openPalette'),
    openSwitcher: record('openSwitcher'),
  };
  const ids = [
    'layout.split-right',
    'app.palette',
    'app.session-switcher',
    'session.new',
    'session.spawn-prompt',
    'session.add-child',
    'session.kill',
    'session.reconnect',
    'session.open-new-tab',
    'session.open-with-children',
    'session.mark-seen',
    'session.dismiss',
    'session.snooze-1h',
    'session.mark-unseen',
    'session.nudge',
    'session.tell-pm',
    'session.messages',
  ];
  for (const id of ids) COMMAND_BY_ID.get(id).run(ctx);
  assert.deepEqual(calls, [
    ['layout', {name: 'split', to: 'right'}],
    ['openPalette'],
    ['openSwitcher'],
    ['newSession'],
    ['spawnPrompt'],
    ['addChild'],
    ['killSession'],
    ['reconnectSession'],
    ['openInNewTab'],
    ['openWithChildren'],
    ['markSeen'],
    ['dismissAttention'],
    ['snoozeAttention', '1h'],
    ['markUnseen'],
    ['nudge'],
    ['tellPm'],
    ['toggleMessages'],
  ]);
});

test('Open the browser is offered when a gateway has one', () => {
  const offered = (browser) => availableCommands({browser}).some((item) => item.id === 'view.browser');
  assert.equal(offered(null), false);
  assert.equal(offered('g1'), true);
  let opened = null;
  COMMAND_BY_ID.get('view.browser').run({browser: 'g1', openBrowser: (gateway) => (opened = gateway)});
  assert.equal(opened, 'g1');
});
