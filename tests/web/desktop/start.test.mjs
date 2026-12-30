// The desktop app's starting of sessions: the dialog's calls on the Rust core, and the decisions that need no DOM.
import assert from 'node:assert/strict';
import test from 'node:test';
import '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/sidebar/${name}`, import.meta.url).href);
const model = await load('start-model.js');
const palette = (name) => import(new URL(`../../../desktop/app/ui/palette/${name}`, import.meta.url).href);
const {COMMANDS} = await palette('commands.js');
const {resolveKeymap, commandForEvent} = await palette('keymap.js');

const calls = (results = {}) => {
  const made = [];
  const core = {};
  for (const name of [
    'environments',
    'providers',
    'providerModels',
    'providerSpend',
    'sessionCreate',
    'sessionSpawn',
  ]) {
    core[name] = (...args) => {
      made.push([name, ...args]);
      return Promise.resolve(results[name] ?? {});
    };
  }
  return {core, made};
};

test('each dashboard read calls its own command, with the provider id and query decoded', async () => {
  const {core, made} = calls();
  const {fetchJson} = model.startCalls(core, 'g1', null);
  await fetchJson('/api/environments');
  await fetchJson('/api/providers?keys=0');
  await fetchJson('/api/providers/a%2Fb/models?agent=claude&environment=local%20box');
  await fetchJson('/api/providers/team/spend?environment=local');
  assert.deepEqual(made, [
    ['environments', 'g1'],
    ['providers', 'g1'],
    ['providerModels', 'g1', 'a/b', 'claude', 'local box'],
    ['providerSpend', 'g1', 'team', 'local'],
  ]);
});

test('an unknown URL is refused and never reaches the core', async () => {
  const {core, made} = calls();
  const {fetchJson} = model.startCalls(core, 'g1', null);
  await assert.rejects(fetchJson('/api/sessions'), /can’t read/);
  await assert.rejects(fetchJson('https://example.com/api/environments'), /can’t read/);
  assert.deepEqual(made, []);
});

test('a create picks the command by path, and a child sends the parent uid instead of its name', async () => {
  const {core, made} = calls({sessionCreate: {gateway: 'g1', uid: 'u1'}, sessionSpawn: {gateway: 'g1', uid: 'u2'}});
  const parent = {gateway: 'g1', uid: 'uid-parent', name: 'pm'};
  const {createSession} = model.startCalls(core, 'g1', parent);
  const shell = await createSession({path: '/api/sessions', body: {name: 'web', environment: 'local'}});
  assert.deepEqual(shell, {gateway: 'g1', uid: 'u1'});
  const child = await createSession({
    path: '/api/spawn',
    body: {
      name: 'kid',
      environment: 'local',
      agent: 'claude',
      provider: 'plan',
      parent: 'pm',
      prompt: 'fix the tests',
    },
  });
  assert.deepEqual(child, {gateway: 'g1', uid: 'u2'});
  assert.deepEqual(made, [
    ['sessionCreate', 'g1', {name: 'web', environment: 'local'}],
    [
      'sessionSpawn',
      'g1',
      'uid-parent',
      {name: 'kid', environment: 'local', agent: 'claude', provider: 'plan', prompt: 'fix the tests'},
    ],
  ]);
});

test('a core problem becomes the dashboard error, and a spawn warning comes back', async () => {
  const core = {
    sessionSpawn: () => Promise.reject({kind: 'ended'}),
    sessionCreate: () => Promise.resolve({gateway: 'g1', uid: 'u1', warning: 'The spending limit is close.'}),
  };
  const {createSession} = model.startCalls(core, 'g1', null);
  await assert.rejects(createSession({path: '/api/spawn', body: {name: 'a'}}), /This session has ended/);
  const created = await createSession({path: '/api/sessions', body: {name: 'a'}});
  assert.equal(created.warning, 'The spending limit is close.');
});

const overview = (statuses) => ({
  gateways: statuses.map((status, i) => ({id: `g${i + 1}`, label: `G${i + 1}`, status: {kind: status}})),
});

test('the new-session key picks the open session’s gateway, else the first connected one', () => {
  assert.equal(model.newSessionGateway(overview(['connected', 'connected']), {gateway: 'g2'}), 'g2');
  assert.equal(model.newSessionGateway(overview(['connected', 'connected']), {gateway: 'g1'}), 'g1');
  assert.equal(model.newSessionGateway(overview(['offline', 'connected']), {gateway: 'g1'}), 'g2');
  assert.equal(model.newSessionGateway(overview(['offline', 'connecting']), null), null);
  assert.equal(model.newSessionGateway(null, {gateway: 'g1'}), null);
});

const pending = {gateway: 'g1', uid: 'u-new', openedKey: 'g1/old', at: 1000};
const keysWith = (...list) => new Set(list);

test('a started session opens once the tree has it, and waits until then', () => {
  assert.equal(model.pendingDecision(pending, {keys: keysWith(), openKey: 'g1/old', now: 2000}), 'wait');
  assert.equal(model.pendingDecision(pending, {keys: keysWith('g1/u-new'), openKey: 'g1/old', now: 2000}), 'open');
});

test('a started session is dropped after another session was opened or 30 seconds passed', () => {
  const keys = keysWith('g1/u-new');
  assert.equal(model.pendingDecision(pending, {keys, openKey: 'g1/other', now: 2000}), 'drop');
  assert.equal(model.pendingDecision(pending, {keys, openKey: 'g1/old', now: 1000 + 29999}), 'open');
  assert.equal(model.pendingDecision(pending, {keys, openKey: 'g1/old', now: 1000 + 30000}), 'drop');
});

test('leaving a session for the Overview drops its pending start, while a start from the Overview keeps waiting', () => {
  const keys = keysWith('g1/u-new');
  assert.equal(model.pendingDecision(pending, {keys, openKey: null, now: 2000}), 'drop');
  const fromOverview = {...pending, openedKey: null};
  assert.equal(model.pendingDecision(fromOverview, {keys, openKey: null, now: 2000}), 'open');
  assert.equal(model.pendingDecision(fromOverview, {keys, openKey: 'g1/other', now: 2000}), 'drop');
});

test('without a uid the new session is never matched by name', () => {
  const noUid = {...pending, uid: null};
  assert.equal(model.pendingDecision(noUid, {keys: keysWith('g1/u-new'), openKey: 'g1/old', now: 2000}), 'drop');
});

test('Cmd+N on macOS and Ctrl+Shift+N elsewhere start a session', () => {
  const press = (key, held) => ({
    key,
    metaKey: held.includes('meta'),
    ctrlKey: held.includes('ctrl'),
    shiftKey: held.includes('shift'),
    altKey: held.includes('alt'),
  });
  const commandOf = (event, isMac) => commandForEvent(resolveKeymap(COMMANDS, {}, isMac), event);
  assert.equal(commandOf(press('n', 'meta'), true), 'session.new');
  assert.equal(commandOf(press('n', 'ctrl shift'), false), 'session.new');
  assert.equal(commandOf(press('n', 'ctrl'), false), null);
  assert.equal(commandOf(press('n', 'meta shift'), true), null);
});
