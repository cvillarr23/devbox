import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {actionItems, handUpTarget, shellsOf, childrenOf, openPr, attentionCommand, attentionError} =
  await ui('session/session-actions.js');
const {ATTENTION} = await ui('fixtures/data.js');

const ids = (items) => items.map((i) => (i === '-' ? '-' : i.id));

test('every action is offered, with Kill last after a divider', () => {
  assert.deepEqual(ids(actionItems({name: 'a', kind: 'agent'})), [
    'open',
    'terminal',
    'handoff',
    'succeed',
    'restart',
    'copy',
    '-',
    'kill',
  ]);
  assert.equal(actionItems({name: 'a'}).at(-1).danger, true);
});

test('the page you are on has no Open or Terminal', () => {
  assert.deepEqual(ids(actionItems({name: 'a'}, {hide: ['open', 'terminal']})), [
    'handoff',
    'succeed',
    'restart',
    'copy',
    '-',
    'kill',
  ]);
});

test('a scratch shell, or a session with hand-off off, has no Hand off', () => {
  assert.ok(!ids(actionItems({name: 'a', kind: 'shell'})).includes('handoff'));
  assert.ok(!ids(actionItems({name: 'a', handoff: 'off'})).includes('handoff'));
});

test('a scratch shell has no Hand off to a new session; hand-off off keeps it', () => {
  assert.ok(!ids(actionItems({name: 'a', kind: 'shell'})).includes('succeed'));
  assert.ok(ids(actionItems({name: 'a', handoff: 'off'})).includes('succeed'));
});

test('the children that move to a successor leave out shells, other parents and ended links', () => {
  const list = [
    {name: 'pm'},
    {name: 'a', parent: 'pm:0'},
    {name: 'b', parent: 'pm'},
    {name: 'pm-sh', kind: 'shell', parent: 'pm'},
    {name: 'c', parent: 'other'},
    {name: 'd', parent: 'pm', parent_gone: true},
  ];
  assert.deepEqual(childrenOf({name: 'pm'}, list), ['a', 'b']);
});

test('page entries sit above the divider', () => {
  const items = ids(actionItems({name: 'a'}, {extra: [{id: 'message', label: 'Message'}]}));
  assert.ok(items.indexOf('message') < items.indexOf('-'));
});

test('open items hand up to the live parent, and nowhere when it has ended', () => {
  const pm = {name: 'pm'},
    child = {name: 'c', parent: 'pm:0'};
  assert.equal(handUpTarget(child, [pm, child]), 'pm');
  assert.equal(handUpTarget(child, [child]), '');
  assert.equal(handUpTarget({...child, parent_gone: true}, [pm, child]), '');
  assert.equal(handUpTarget(pm, [pm, child]), '');
});

test('scratch shells end with their parent', () => {
  const list = [{name: 'c'}, {name: 'c-sh', kind: 'shell', parent: 'c'}, {name: 'o-sh', kind: 'shell', parent: 'o'}];
  assert.deepEqual(shellsOf({name: 'c'}, list), ['c-sh']);
});

test('a watcher PR becomes the PR component props, and merged or closed ones are left out', () => {
  assert.deepEqual(openPr({ref: 'acme/web#12', lifecycle: 'draft', checks: 'FAILURE', url: 'https://x/12'}), {
    repo: 'acme/web',
    n: 12,
    state: 'draft',
    title: undefined,
    url: 'https://x/12',
    checks: 'fail',
  });
  assert.equal(openPr({ref: 'acme/web#12', lifecycle: 'merged'}), null);
  assert.equal(openPr({ref: 'acme/web#12', lifecycle: 'closed'}), null);
  assert.equal(openPr({ref: 'nonsense'}), null);
});

test('past the high context level the succession entry is suggested for a PM only', () => {
  const find = (s) => actionItems(s).find((i) => i.id === 'succeed');
  assert.equal(find({name: 'a', children: ['b'], usage: {level: 'high', pct: 85}}).suggested, true);
  assert.equal(find({name: 'a', children: [], usage: {level: 'high', pct: 85}}).suggested, undefined); // a worker auto-compacts
  assert.equal(find({name: 'a', usage: {level: 'warn', pct: 65}}).suggested, undefined);
  assert.equal(find({name: 'a'}).suggested, undefined);
});

test('a session with attention gets its attention actions first, then the session actions, Copy name and Kill', () => {
  assert.deepEqual(ids(actionItems({name: 'a', attention: ATTENTION.unreaped}, {pm: 'pm-web'})), [
    'snooze-1h',
    'snooze-tomorrow',
    'snooze-next',
    'dismiss',
    'unseen',
    'tellPm',
    'workflow',
    '-',
    'open',
    'terminal',
    'handoff',
    'succeed',
    'restart',
    'copy',
    '-',
    'kill',
  ]);
  assert.deepEqual(ids(actionItems({name: 'a', attention: ATTENTION.idle}, {hide: ['open', 'terminal']})), [
    'workflow',
    '-',
    'handoff',
    'succeed',
    'restart',
    'copy',
    '-',
    'kill',
  ]);
  assert.ok(!ids(actionItems({name: 'a', attention: ATTENTION.unreaped})).includes('tellPm'), 'no live PM, no Tell PM');
});

async function withFetch(reply, run) {
  const calls = [];
  const saved = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    calls.push([url, JSON.parse(options.body)]);
    return reply();
  };
  try {
    return [await run(), calls];
  } finally {
    globalThis.fetch = saved;
  }
}
const ok = () => ({ok: true, status: 200, json: async () => ({})});

test('attention commands post the action with base_rev, and Nudge and Tell PM send a message', async () => {
  const s = {name: 'api-auth', attention: ATTENTION.prReady};
  let [ran, calls] = await withFetch(ok, () => attentionCommand('dismiss', s));
  assert.equal(ran, true);
  assert.deepEqual(calls, [['/api/sessions/api-auth/attention', {action: 'dismiss', base_rev: 3}]]);
  [, calls] = await withFetch(ok, () => attentionCommand('nudge', s));
  assert.equal(calls[0][0], '/api/sessions/api-auth/messages');
  assert.equal(calls[0][1].to, 'pm');
  [, calls] = await withFetch(ok, () => attentionCommand('tellPm', s, {pm: 'pm-web'}));
  assert.equal(calls[0][0], '/api/sessions/pm-web/messages');
  assert.match(calls[0][1].body, /^api-auth is done/);
  [ran, calls] = await withFetch(ok, () => attentionCommand('copy', s));
  assert.equal(ran, false);
  assert.deepEqual(calls, []);
});

test('a stale rev reads as someone else having acted first', async () => {
  const stale = () => ({ok: false, status: 409, json: async () => ({error: 'stale base_rev'})});
  await assert.rejects(
    withFetch(stale, () => attentionCommand('snooze-1h', {name: 'a', attention: ATTENTION.prReady})),
    (e) => {
      assert.equal(e.status, 409);
      assert.match(attentionError(e), /changed since the page loaded/);
      return true;
    },
  );
  assert.equal(attentionError(new Error('boom')), 'boom');
});
