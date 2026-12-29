import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const cards = await ui('session/cards-model.js');
const {arrange} = cards;
const sessions = [
  {name: 's10', last_activity_at: 10, agent_names: ['claude']},
  {name: 's2', last_activity_at: 20, agent_names: ['codex']},
  {name: 'unknown', last_activity_at: null, agent_names: []},
];
test('newest first, unknown last, and ascending reverses known values', () => {
  assert.deepEqual(
    arrange(sessions, 'last_activity_at', 'desc', 'none')[0][1].map((s) => s.name),
    ['s2', 's10', 'unknown'],
  );
  assert.deepEqual(
    arrange(sessions, 'last_activity_at', 'asc', 'none')[0][1].map((s) => s.name),
    ['s10', 's2', 'unknown'],
  );
});
test('natural name order and agent grouping preserve every session', () => {
  assert.deepEqual(
    arrange(sessions, 'name', 'asc', 'none')[0][1].map((s) => s.name),
    ['s2', 's10', 'unknown'],
  );
  const groups = arrange(sessions, 'name', 'asc', 'agent');
  assert.equal(groups.length, 3);
  assert.equal(groups.flatMap((g) => g[1]).length, 3);
});
const family = [
  {name: 'pm', status: 'idle'},
  {name: 'a', parent: 'pm', status: 'waiting'},
  {name: 'b', parent: 'pm:0', status: 'working'},
  {name: 'a1', parent: 'a', status: 'working'},
  {name: 'sh', parent: 'pm', kind: 'shell', status: 'idle'},
  {name: 'orphan', parent: 'gone', status: 'idle'},
];
test('grouping by parent puts children under their PM and leaves the rest on top', () => {
  const groups = cards.arrange(family, 'name', 'asc', 'parent');
  assert.deepEqual(
    groups.map((g) => g[0]),
    ['', 'a', 'pm'],
  );
  assert.deepEqual(
    groups.find((g) => g[0] === 'pm')[1].map((s) => s.name),
    ['a', 'b', 'sh'],
  );
  assert.ok(groups[0][1].some((s) => s.name === 'orphan'));
});
test('a PM summarises its children and everything below them', () => {
  const sum = cards.summary(family, 'pm');
  assert.equal(sum.children, 2, 'shells are not children');
  assert.equal(sum.total, 3);
  assert.equal(sum.aggregate, '1 waiting, 2 working', 'shells are left out');
  assert.equal(cards.summary(family, 'b').total, 0);
});
test('parent ended marks a child whose parent is gone, but never a shell', () => {
  assert.ok(cards.parentEnded(family, family[5]));
  assert.ok(!cards.parentEnded(family, family[1]));
  assert.ok(!cards.parentEnded(family.slice(1), {name: 'sh', parent: 'pm', kind: 'shell'}));
});
test('a PM counts the open Needs-me items of everything below it', () => {
  const tree = [
    {name: 'pm', needs_open: 1},
    {name: 'a', parent: 'pm', needs_open: 2},
    {name: 'a1', parent: 'a', needs_open: 3},
    {name: 'x', needs_open: 9},
    {name: 'stale', parent: 'pm', parent_gone: true, needs_open: 4},
  ];
  assert.equal(cards.summary(tree, 'pm').needs, 5, 'a link to an ended parent whose name was reused does not count');
  assert.equal(cards.summary(tree, 'a1').needs, 0);
});
