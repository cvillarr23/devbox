import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from './_load.mjs';

const {actionItems, handUpTarget, shellsOf, openPr} = await ui('session-actions.js');

const ids = (items) => items.map((i) => (i === '-' ? '-' : i.id));

test('every action is offered, with Kill last after a divider', () => {
  assert.deepEqual(ids(actionItems({name: 'a', kind: 'agent'})), ['open', 'terminal', 'handoff', 'restart', '-', 'kill']);
  assert.equal(actionItems({name: 'a'}).at(-1).danger, true);
});

test('the page you are on has no Open or Terminal', () => {
  assert.deepEqual(ids(actionItems({name: 'a'}, {hide: ['open', 'terminal']})), ['handoff', 'restart', '-', 'kill']);
});

test('a scratch shell, or a session with hand-off off, has no Hand off', () => {
  assert.ok(!ids(actionItems({name: 'a', kind: 'shell'})).includes('handoff'));
  assert.ok(!ids(actionItems({name: 'a', handoff: 'off'})).includes('handoff'));
});

test('page entries sit above the divider', () => {
  const items = ids(actionItems({name: 'a'}, {extra: [{id: 'message', label: 'Message'}]}));
  assert.ok(items.indexOf('message') < items.indexOf('-'));
});

test('open items hand up to the live parent, and nowhere when it has ended', () => {
  const pm = {name: 'pm'}, child = {name: 'c', parent: 'pm:0'};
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
  assert.deepEqual(openPr({ref: 'acme/web#12', lifecycle: 'draft', checks: 'FAILURE', url: 'https://x/12'}),
    {repo: 'acme/web', n: 12, state: 'draft', title: undefined, url: 'https://x/12', checks: 'fail'});
  assert.equal(openPr({ref: 'acme/web#12', lifecycle: 'merged'}), null);
  assert.equal(openPr({ref: 'acme/web#12', lifecycle: 'closed'}), null);
  assert.equal(openPr({ref: 'nonsense'}), null);
});
